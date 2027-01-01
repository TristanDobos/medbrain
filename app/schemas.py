"""Response shapes of the API. All times are UTC."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field


class SourceReference(BaseModel):
    type: str
    ref: str
    message_id: str | None
    received_at: datetime


class Prescription(BaseModel):
    order_id: str
    version: int
    status: str
    sukl_code: str
    drug_name: str
    dosage: str
    route: str
    valid_from: datetime
    valid_to: datetime | None
    recorded_at: datetime
    source: SourceReference


class Administration(BaseModel):
    source_system: str
    administration_id: str
    order_id: str | None
    source_version: int | None
    status: str
    sukl_code: str
    dose_value: Decimal
    dose_unit: str
    # NULL when the local time is ambiguous; the candidates are then listed.
    administered_at: datetime | None
    time_status: str
    administered_at_candidates: list[datetime] | None = None
    source: SourceReference


class AdministrationEvent(BaseModel):
    """One administration: a single report, or an HL7 and FHIR pair.

    No dose or time is chosen for a pair; read them from each report.
    """

    sukl_code: str
    matched: bool
    conflicts: list[str]
    # Another pairing was possible; a person should check it.
    ambiguous_match: bool
    reports: list[Administration]


class Warning(BaseModel):
    code: str
    message: str
    sources: list[SourceReference]


class Medications(BaseModel):
    patient_id: int
    at: datetime
    known_at: datetime
    prescriptions: list[Prescription]
    administrations: list[AdministrationEvent]
    warnings: list[Warning]


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    at: AwareDatetime
    known_at: AwareDatetime


class AnswerFact(BaseModel):
    fact_id: str
    kind: str
    text: str
    source_ids: list[str]


class AnswerSource(SourceReference):
    source_id: str


class Answer(BaseModel):
    """`answer` is rendered from `facts`; the model writes none of it."""

    status: Literal["answered", "refused", "insufficient_information", "abstained"]
    reason: str | None
    answer: str
    facts: list[AnswerFact]
    sources: list[AnswerSource]
    warnings: list[Warning]
    at: datetime
    known_at: datetime
    model: str
