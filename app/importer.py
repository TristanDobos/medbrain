"""Idempotent, order-independent persistence of parsed source messages.

A record's identity includes a fingerprint of its content, so a repeated delivery
changes nothing and every distinct state is kept. When several files carry the same
state, the one received first is its source. Which state is current is decided by
the views in app/views.py, never by import order.
"""

import hashlib
import json
from dataclasses import asdict
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters import ADAPTERS
from app.models import MedicationAdministration, MedicationOrder, Patient, SourceMessage
from app.records import OrderRecord


def import_message(
    session: Session, source_ref: str, received_at: datetime, payload: bytes, key: bytes
) -> None:
    """Import one file. The caller owns the transaction."""
    source_type = source_ref.split("/")[0]
    if source_type not in ADAPTERS:
        raise ValueError("unknown source type")
    parsed = ADAPTERS[source_type](payload, received_at, key)

    source = session.scalar(
        select(SourceMessage).filter_by(source_type=source_type, source_ref=source_ref)
    )
    if source is None:
        source = SourceMessage(
            source_type=source_type,
            source_ref=source_ref,
            message_id=parsed.message_id,
            received_at=received_at,
        )
        session.add(source)
        session.flush()

    for record in parsed.records:
        _store(session, record, source, parsed.exported_at)


def _fingerprint(record) -> str:
    content = asdict(record)
    # Derived from delivery time for HL7, so a redelivery could differ in these.
    if content.get("source_system") == "hl7":
        for name in ("administered_at", "time_status", "source_updated_at"):
            del content[name]
    encoded = json.dumps(content, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _patient_id(session: Session, pseudonym: str | None) -> int | None:
    if pseudonym is None:
        return None
    patient = session.scalar(select(Patient).filter_by(pseudonym=pseudonym))
    if patient is None:
        patient = Patient(pseudonym=pseudonym)
        session.add(patient)
        session.flush()
    return patient.id


def _store(session: Session, record, source: SourceMessage, exported_at) -> None:
    values = asdict(record)
    values["patient_id"] = _patient_id(session, values.pop("pseudonym"))
    values["fingerprint"] = _fingerprint(record)

    if isinstance(record, OrderRecord):
        model = MedicationOrder
        identity = ("order_id", "version", "fingerprint")
    else:
        model = MedicationAdministration
        identity = ("source_system", "administration_id", "fingerprint")

    row = session.scalar(select(model).filter_by(**{name: values[name] for name in identity}))
    if row is None:
        row = model(**values, source_message_id=source.id)
        if exported_at:
            row.last_exported_at = exported_at
        session.add(row)
    else:
        first = session.get(SourceMessage, row.source_message_id)
        if (source.received_at, source.source_ref) < (first.received_at, first.source_ref):
            for name, value in values.items():
                setattr(row, name, value)
            row.source_message_id = source.id
        if exported_at:
            row.last_exported_at = max(row.last_exported_at, exported_at)
    session.flush()
