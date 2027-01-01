"""Idempotent, order-independent persistence of parsed source messages.

Importing a file again changes nothing. Orders are kept once per export. An
administration is identified by a fingerprint of its content, and when several files
carry the same content, the one received first is its source. Which state applies is
decided by app/views.py, never by import order.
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
    if isinstance(record, OrderRecord):
        _store_order(session, values | {"exported_at": exported_at}, source)
    else:
        _store_administration(session, values | {"fingerprint": _fingerprint(record)}, source)
    session.flush()


def _store_order(session: Session, values: dict, source: SourceMessage) -> None:
    """One row per export, so that the state known at any past moment can be rebuilt."""
    row = session.scalar(
        select(MedicationOrder).filter_by(
            order_id=values["order_id"], version=values["version"], source_message_id=source.id
        )
    )
    if row is None:
        session.add(MedicationOrder(**values, source_message_id=source.id))
    elif any(getattr(row, name) != value for name, value in values.items()):
        raise ValueError("order differs from what was imported from this file before")


def _store_administration(session: Session, values: dict, source: SourceMessage) -> None:
    identity = ("source_system", "administration_id", "fingerprint")
    row = session.scalar(
        select(MedicationAdministration).filter_by(**{name: values[name] for name in identity})
    )
    if row is None:
        session.add(MedicationAdministration(**values, source_message_id=source.id))
        return
    first = session.get(SourceMessage, row.source_message_id)
    if (source.received_at, source.source_ref) < (first.received_at, first.source_ref):
        for name, value in values.items():
            setattr(row, name, value)
        row.source_message_id = source.id
