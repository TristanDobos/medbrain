import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.matching import match
from app.schemas import Administration, SourceReference

START = datetime(2026, 10, 24, 6, 0, tzinfo=UTC)


def report(system, name, minutes, code="0094114", dose="5", candidates=None):
    return Administration(
        source_system=system,
        administration_id=name,
        order_id=None,
        source_version=None,
        status="completed",
        sukl_code=code,
        dose_value=Decimal(dose),
        dose_unit="mg",
        administered_at=None if candidates else START + timedelta(minutes=minutes),
        time_status="ambiguous" if candidates else "exact",
        administered_at_candidates=candidates,
        source=SourceReference(type=system, ref=name, message_id=None, received_at=START),
    )


def shape(events):
    return [
        ([r.administration_id for r in e.reports], e.ambiguous_match, e.conflicts) for e in events
    ]


def test_five_minutes_is_inclusive_and_doses_do_not_block_matching():
    near = match([report("hl7", "h", 0), report("fhir", "f", 5, dose="2.5")])
    assert shape(near) == [(["h", "f"], False, ["dose"])]
    far = match([report("hl7", "h", 0), report("fhir", "f", 5.02)])
    assert [e.matched for e in far] == [False, False]


def test_never_pairs_one_source_with_itself_or_different_codes():
    events = match([
        report("hl7", "h1", 0),
        report("hl7", "h2", 0),
        report("fhir", "f", 0, code="0047721"),
    ])
    assert [e.matched for e in events] == [False, False, False]


def test_one_to_one_closest_first_and_flagged():
    reports = [report("hl7", "h", 0), report("fhir", "far", 4), report("fhir", "near", 1)]
    expected = [(["h", "near"], True, []), (["far"], True, [])]
    for seed in range(6):
        assert shape(match(random.Random(seed).sample(reports, 3))) == expected


def test_closest_first_can_miss_a_pair():
    """A documented limitation: h1-f1 and h2-f2 would both be within tolerance."""
    events = match([
        report("hl7", "h1", 0),
        report("fhir", "f1", 3),
        report("hl7", "h2", 4),
        report("fhir", "f2", 8),
    ])
    assert shape(events) == [(["h1"], True, []), (["h2", "f1"], True, []), (["f2"], True, [])]


def test_ambiguous_time_is_flagged_but_not_paired():
    readings = [START, START + timedelta(hours=1)]
    events = match([report("hl7", "h", 0, candidates=readings), report("fhir", "f", 1)])
    assert [(e.matched, e.ambiguous_match) for e in events] == [(False, True), (False, True)]
