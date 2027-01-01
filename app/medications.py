"""Bitemporal medication query: what applied at `at`, as far as we knew at `known_at`."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.normalize import local_candidates
from app.schemas import Administration, Medications, Prescription, SourceReference, Warning
from app.views import latest_administrations, latest_orders

WINDOW = timedelta(hours=24)
_KNOWN = "s.received_at <= :known_at"
_SOURCE = "s.source_type, s.source_ref, s.message_id, s.received_at"

# Versions are resolved across all patients before filtering, so a correction that
# moves a record to another patient removes it from the first one.
# A stopped ("ukoncena") order still applied until valid_to.
_PRESCRIPTIONS = f"""
    SELECT r.*, {_SOURCE}
    FROM ({latest_orders(_KNOWN)}) r
    JOIN source_messages s ON s.id = r.source_message_id
    WHERE r.patient_id = :patient_id
      AND r.valid_from <= :at
      AND (r.valid_to > :at OR (r.valid_to IS NULL AND r.status = 'platna'))
    ORDER BY r.order_id
"""

# Rows without a UTC time are narrowed down in Python from their local time.
_ADMINISTRATIONS = f"""
    SELECT r.*, {_SOURCE}
    FROM ({latest_administrations(_KNOWN)}) r
    JOIN source_messages s ON s.id = r.source_message_id
    WHERE (r.patient_id = :patient_id OR r.patient_id IS NULL)
      AND NOT r.voided
      AND (r.administered_at IS NULL
           OR (r.administered_at > :since AND r.administered_at <= :at))
    ORDER BY r.administered_at, r.source_system, r.administration_id
"""


def _source(row) -> SourceReference:
    return SourceReference(
        type=row["source_type"],
        ref=row["source_ref"],
        message_id=row["message_id"],
        received_at=row["received_at"],
    )


def _fields(row, model) -> dict:
    return {name: row[name] for name in model.model_fields if name in row}


def medications(session: Session, patient_id: int, at: datetime, known_at: datetime) -> Medications:
    at, known_at = at.astimezone(UTC), known_at.astimezone(UTC)
    since = at - WINDOW
    params = {"patient_id": patient_id, "at": at, "known_at": known_at, "since": since}

    prescriptions = [
        Prescription(**_fields(row, Prescription), source=_source(row))
        for row in session.execute(text(_PRESCRIPTIONS), params).mappings()
    ]

    administrations, unattributed, ambiguous = [], [], []
    for row in session.execute(text(_ADMINISTRATIONS), params).mappings():
        candidates = None
        if row["administered_at"] is None:
            candidates = local_candidates(row["administered_local"])
            if not any(since < candidate <= at for candidate in candidates):
                continue
        if row["patient_id"] is None:
            unattributed.append(_source(row))
            continue
        if candidates:
            ambiguous.append(_source(row))
        administrations.append(
            Administration(
                **_fields(row, Administration),
                administered_at_candidates=candidates,
                source=_source(row),
            )
        )

    warnings = []
    if ambiguous:
        warnings.append(
            Warning(
                code="ambiguous_time",
                message="Time falls in a repeated local hour; at least one reading is in the window.",
                sources=ambiguous,
            )
        )
    if unattributed:
        warnings.append(
            Warning(
                code="unattributed_administrations",
                message="Administrations in this window name no patient and may belong to this one.",
                sources=unattributed,
            )
        )
    return Medications(
        patient_id=patient_id,
        at=at,
        known_at=known_at,
        prescriptions=prescriptions,
        administrations=administrations,
        warnings=warnings,
    )
