"""Pair the box (HL7) and nurse (FHIR) reports of one administration.

The inputs are one patient's current, non-voided reports. Rule: same SUKL code,
different source, times at most five minutes apart, one-to-one. Doses are not
compared for matching, so that different doses surface as a conflict.
See README.md for the limitations.
"""

from collections import Counter
from datetime import timedelta
from itertools import product

from app.schemas import Administration, AdministrationEvent

TOLERANCE = timedelta(minutes=5)


def _times(report: Administration) -> list:
    """Possible instants: two for an ambiguous local time."""
    if report.administered_at:
        return [report.administered_at]
    return report.administered_at_candidates


def _order(report: Administration) -> tuple:
    """A stable order that does not depend on database ids or import order."""
    return (min(_times(report)), report.source_system, report.administration_id)


def match(reports: list[Administration]) -> list[AdministrationEvent]:
    reports = sorted(reports, key=_order)
    hl7 = [i for i, r in enumerate(reports) if r.source_system == "hl7"]
    fhir = [i for i, r in enumerate(reports) if r.source_system == "fhir"]

    candidates = []  # (time difference, hl7 index, fhir index)
    for h, f in product(hl7, fhir):
        if reports[h].sukl_code != reports[f].sukl_code:
            continue
        gap = min(abs(a - b) for a, b in product(_times(reports[h]), _times(reports[f])))
        if gap <= TOLERANCE:
            candidates.append((gap, h, f))

    # Closest pairs first. A report with an ambiguous time is never paired, because
    # pairing it would amount to choosing one of its two readings.
    partner: dict[int, int] = {}
    for _, h, f in sorted(candidates):
        timed = reports[h].administered_at and reports[f].administered_at
        if timed and h not in partner and f not in partner:
            partner[h], partner[f] = f, h

    # A pairing is uncertain if it was not the only possible one.
    degree = Counter(i for _, h, f in candidates for i in (h, f))
    uncertain: set[int] = set()
    for _, h, f in candidates:
        if degree[h] > 1 or degree[f] > 1 or not (
            reports[h].administered_at and reports[f].administered_at
        ):
            uncertain.update((h, f))
    # Spread to everything linked by candidates.
    while True:
        linked = {i for _, h, f in candidates if {h, f} & uncertain for i in (h, f)}
        if linked <= uncertain:
            break
        uncertain |= linked

    events = []
    for i, report in enumerate(reports):
        j = partner.get(i)
        if j is not None and j < i:
            continue  # already reported with its partner
        members = [report] if j is None else [report, reports[j]]
        members.sort(key=lambda r: r.source_system, reverse=True)  # hl7, then fhir
        doses = {(r.dose_value, r.dose_unit) for r in members}
        events.append(
            AdministrationEvent(
                sukl_code=report.sukl_code,
                matched=j is not None,
                conflicts=["dose"] if len(doses) > 1 else [],
                ambiguous_match=i in uncertain,
                reports=members,
            )
        )
    return events
