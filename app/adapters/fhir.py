"""FHIR R4 MedicationAdministration, one resource version per file."""

import json
from datetime import datetime
from decimal import Decimal

from app.normalize import normalize_dose, normalize_sukl, parse_iso_utc, pseudonymize, redact
from app.records import AdministrationRecord, ParsedMessage

SUKL_SYSTEM = "https://example.cz/kod-sukl"
BIRTH_NUMBER_SYSTEM = "https://example.cz/rodne-cislo"


def parse(payload: bytes, received_at: datetime, key: bytes) -> ParsedMessage:
    resource = json.loads(payload, parse_float=Decimal)
    if resource.get("resourceType") != "MedicationAdministration":
        raise ValueError("resource is not a MedicationAdministration")

    # A missing identifier is kept as an unknown patient, never guessed from other text.
    identifier = resource.get("subject", {}).get("identifier", {})
    pseudonym = None
    if identifier.get("system") == BIRTH_NUMBER_SYSTEM:
        pseudonym = pseudonymize(identifier.get("value"), key)

    dose = resource["dosage"]["dose"]
    value, unit = normalize_dose(Decimal(str(dose["value"])), dose.get("code") or dose["unit"])
    notes = "\n".join(note["text"] for note in resource.get("note", []))

    record = AdministrationRecord(
        source_system="fhir",
        administration_id=resource["id"],
        source_version=int(resource["meta"]["versionId"]),
        source_updated_at=parse_iso_utc(resource["meta"]["lastUpdated"]),
        pseudonym=pseudonym,
        status=resource["status"],
        sukl_code=normalize_sukl(_medication_code(resource)),
        administered_at=parse_iso_utc(resource["effectiveDateTime"]),
        time_status="exact",
        dose_value=value,
        dose_unit=unit,
        note=redact(notes) or None,
    )
    return ParsedMessage(message_id=None, records=[record])


def _medication_code(resource: dict) -> str:
    """Read the code inline or from a contained Medication."""
    concept = resource.get("medicationCodeableConcept")
    if concept is None:
        reference = resource.get("medicationReference", {}).get("reference", "")
        concept = next(
            (
                item.get("code")
                for item in resource.get("contained", [])
                if item.get("resourceType") == "Medication" and f"#{item.get('id')}" == reference
            ),
            None,
        )
    for coding in (concept or {}).get("coding", []):
        if coding.get("system") == SUKL_SYSTEM:
            return coding.get("code")
    raise ValueError("no SUKL medication code")
