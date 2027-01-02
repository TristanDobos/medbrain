"""Database tables.

No names, birth numbers or raw message bodies are stored. Notes are redacted first.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

Timestamp = DateTime(timezone=True)


class Patient(Base):
    __tablename__ = "patients"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Keyed hash of the normalized birth number, never the number itself.
    pseudonym: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())


class SourceMessage(Base):
    __tablename__ = "source_messages"
    __table_args__ = (
        UniqueConstraint("source_type", "source_ref"),
        CheckConstraint("source_type IN ('dasta', 'hl7', 'fhir')", name="source_type_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_type: Mapped[str] = mapped_column(String(5))
    # File path as listed in the manifest, e.g. "hl7/0002.hl7".
    source_ref: Mapped[str] = mapped_column(String(255))
    # HL7 MSH-10 or DASTA id_soubor; FHIR files have none. Senders can repeat it.
    message_id: Mapped[str | None] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(Timestamp)


class MedicationOrder(Base):
    __tablename__ = "medication_orders"
    __table_args__ = (
        # One row per export that showed the order: DASTA can change a status without
        # raising the version, and past queries need what each export said.
        UniqueConstraint("order_id", "version", "source_message_id"),
        CheckConstraint("status IN ('platna', 'ukoncena')", name="status_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[int]
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    source_message_id: Mapped[int] = mapped_column(ForeignKey("source_messages.id"))
    status: Mapped[str] = mapped_column(String(16))
    sukl_code: Mapped[str] = mapped_column(String(7))
    drug_name: Mapped[str] = mapped_column(String(255))
    dosage: Mapped[str] = mapped_column(String(255))
    route: Mapped[str] = mapped_column(String(32))
    valid_from: Mapped[datetime] = mapped_column(Timestamp)
    valid_to: Mapped[datetime | None] = mapped_column(Timestamp)
    recorded_at: Mapped[datetime] = mapped_column(Timestamp)
    # DASTA dat_vb of the export this row comes from.
    exported_at: Mapped[datetime] = mapped_column(Timestamp)


class MedicationAdministration(Base):
    __tablename__ = "medication_administrations"
    __table_args__ = (
        UniqueConstraint("source_system", "administration_id", "fingerprint"),
        CheckConstraint("source_system IN ('hl7', 'fhir')", name="source_system_valid"),
        CheckConstraint("action IN ('A', 'U', 'D')", name="action_valid"),
        CheckConstraint(
            "time_status IN ('exact', 'resolved_by_reception', 'ambiguous')",
            name="time_status_valid",
        ),
        CheckConstraint(
            "(administered_at IS NULL) = (time_status = 'ambiguous')",
            name="ambiguous_has_no_time",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_system: Mapped[str] = mapped_column(String(4))
    # HL7 ORC-3 or the FHIR resource id.
    administration_id: Mapped[str] = mapped_column(String(64))
    # FHIR meta.versionId.
    source_version: Mapped[int | None]
    # FHIR meta.lastUpdated or HL7 MSH-7. NULL if MSH-7 falls in a repeated hour.
    source_updated_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # NULL when the source does not identify the patient.
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id"), index=True)
    source_message_id: Mapped[int] = mapped_column(ForeignKey("source_messages.id"))
    # Not a foreign key: orders are versioned and may arrive later.
    order_id: Mapped[str | None] = mapped_column(String(64), index=True)
    # HL7 RXA-21.
    action: Mapped[str | None] = mapped_column(String(1))
    status: Mapped[str] = mapped_column(String(32))
    sukl_code: Mapped[str] = mapped_column(String(7))
    # HL7 RXA-5 display name. FHIR reports carry only the code.
    drug_name: Mapped[str | None] = mapped_column(String(255))
    # UTC. NULL when the local time is ambiguous; see administered_local.
    administered_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # HL7 RXA-3 as sent (Europe/Prague wall clock).
    administered_local: Mapped[str | None] = mapped_column(String(14))
    time_status: Mapped[str] = mapped_column(String(24))
    # Redacted free text. Untrusted input: never treat it as instructions.
    note: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64))
    dose_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    dose_unit: Mapped[str | None] = mapped_column(String(16))
