"""Source-independent records that the adapters produce. They hold no raw identifiers."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class OrderRecord:
    order_id: str
    version: int
    pseudonym: str
    status: str
    sukl_code: str
    drug_name: str
    dosage: str
    route: str
    valid_from: datetime
    valid_to: datetime | None
    recorded_at: datetime


@dataclass(frozen=True)
class AdministrationRecord:
    source_system: str
    administration_id: str
    pseudonym: str | None
    status: str
    sukl_code: str
    administered_at: datetime | None
    time_status: str
    dose_value: Decimal
    dose_unit: str
    source_updated_at: datetime | None
    source_version: int | None = None
    order_id: str | None = None
    action: str | None = None
    administered_local: str | None = None
    drug_name: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class ParsedMessage:
    message_id: str | None
    records: list[OrderRecord] | list[AdministrationRecord]
    # DASTA only: when the export was taken.
    exported_at: datetime | None = None
