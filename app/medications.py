"""Bitemporal medication query: what applied at `at`, as far as we knew at `known_at`."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.matching import match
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

# All of the patient's reports are read and matched before the time window is applied,
# so that the edge of the window cannot split a pair.
_ADMINISTRATIONS = f"""
    SELECT r.*, {_SOURCE}
    FROM ({latest_administrations(_KNOWN)}) r
    JOIN source_messages s ON s.id = r.source_message_id
    WHERE (r.patient_id = :patient_id OR r.patient_id IS NULL)
      AND NOT r.voided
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
    params = {"patient_id": patient_id, "at": at, "known_at": known_at}

    def in_window(report: Administration) -> bool:
        times = report.administered_at_candidates or [report.administered_at]
        return any(since < moment <= at for moment in times)

    prescriptions = [
        Prescription(**_fields(row, Prescription), source=_source(row))
        for row in session.execute(text(_PRESCRIPTIONS), params).mappings()
    ]

    reports, unattributed = [], []
    for row in session.execute(text(_ADMINISTRATIONS), params).mappings():
        candidates = None
        if row["administered_at"] is None:
            candidates = local_candidates(row["administered_local"])
        report = Administration(
            **_fields(row, Administration),
            administered_at_candidates=candidates,
            source=_source(row),
        )
        if row["patient_id"] is not None:
            reports.append(report)
        elif in_window(report):
            unattributed.append(report.source)

    # A pair belongs to the window if either of its reports does.
    administrations = [e for e in match(reports) if any(map(in_window, e.reports))]
    shown = [r for event in administrations for r in event.reports]
    ambiguous = [r.source for r in shown if r.administered_at is None]
    uncertain = [r.source for e in administrations if e.ambiguous_match for r in e.reports]

    warnings = []
    if ambiguous:
        warnings.append(
            Warning(
                code="ambiguous_time",
                message="Time falls in a repeated local hour; at least one reading is in the window.",
                sources=ambiguous,
            )
        )
    if uncertain:
        warnings.append(
            Warning(
                code="ambiguous_match",
                message="More than one HL7/FHIR pairing is possible; check these reports.",
                sources=uncertain,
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
