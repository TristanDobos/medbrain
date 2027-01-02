"""Turn the medication query result into citable facts.

Only whitelisted fields are used. Notes, patient IDs, message IDs and file paths never
reach the model.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.normalize import HOSPITAL_TZ
from app.schemas import Administration, AdministrationEvent, Medications, Prescription


@dataclass(frozen=True)
class Fact:
    fact_id: str
    kind: str  # "prescription" or "administration"
    sukl_code: str
    text: str  # what the user is shown
    data: dict  # what the model sees
    source_ids: tuple[str, ...]


def local(moment: datetime) -> str:
    return moment.astimezone(HOSPITAL_TZ).strftime("%d.%m.%Y %H:%M (UTC%z)")


def dose(value: Decimal, unit: str) -> str:
    return f"{value.normalize():f} {unit}"


def build_facts(result: Medications, drug_names: dict[str, str]) -> tuple[list[Fact], dict]:
    """Return the facts and the sources they cite, keyed S1, S2, ..."""
    sources: dict = {}
    ids: dict[str, str] = {}

    def cite(source) -> str:
        if source.ref not in ids:
            ids[source.ref] = f"S{len(ids) + 1}"
            sources[ids[source.ref]] = source
        return ids[source.ref]

    facts = []
    for number, item in enumerate(result.prescriptions, 1):
        facts.append(_prescription(f"P{number}", item, cite(item.source)))
    for number, event in enumerate(result.administrations, 1):
        cited = tuple(cite(report.source) for report in event.reports)
        name = drug_names.get(event.sukl_code, f"SUKL {event.sukl_code}")
        facts.append(_event(f"A{number}", event, name, cited))
    return facts, sources


def _prescription(fact_id: str, item: Prescription, source_id: str) -> Fact:
    until = local(item.valid_to) if item.valid_to else "no end date"
    text = (
        f"Prescription {item.order_id} version {item.version}: {item.drug_name} "
        f"(SUKL {item.sukl_code}), dosage {item.dosage}, route {item.route}, "
        f"status {item.status}, valid from {local(item.valid_from)}, until {until}. [{source_id}]"
    )
    data = {
        "type": "prescription",
        "drug": item.drug_name,
        "dosage": item.dosage,
        "route": item.route,
        "valid_from": local(item.valid_from),
    }
    return Fact(fact_id, "prescription", item.sukl_code, text, data, (source_id,))


def _report(report: Administration, source_id: str) -> str:
    who = {"hl7": "dispensing box", "fhir": "nurse app"}[report.source_system]
    if report.administered_at:
        when = local(report.administered_at)
    else:
        readings = " or ".join(local(t) for t in report.administered_at_candidates)
        when = f"an uncertain time, {readings}"
    status = "" if report.status in ("CP", "completed") else f", status {report.status}"
    return f"{dose(report.dose_value, report.dose_unit)} at {when}{status} ({who}) [{source_id}]"


def _event(fact_id: str, event: AdministrationEvent, name: str, cited: tuple) -> Fact:
    reports = [_report(r, s) for r, s in zip(event.reports, cited)]
    if "dose" in event.conflicts:
        text = (
            f"Administration of {name}, DOSE CONFLICT: {' versus '.join(reports)}. "
            "Neither value is verified."
        )
    else:
        text = f"Administration of {name}: {'; also reported as '.join(reports)}."
    if event.ambiguous_match:
        text += " Pairing is uncertain: this may be the same dose as another entry."
    data = {
        "type": "dose given",
        "drug": name,
        "reports": [
            {
                "source_id": s,
                "dose": dose(r.dose_value, r.dose_unit),
                "time": local(r.administered_at) if r.administered_at else "uncertain",
            }
            for r, s in zip(event.reports, cited)
        ],
        "dose_conflict": "dose" in event.conflicts,
    }
    return Fact(fact_id, "administration", event.sukl_code, text, data, cited)
