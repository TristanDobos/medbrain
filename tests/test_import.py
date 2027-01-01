import itertools
import random
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from app.importer import import_message
from app.normalize import parse_iso_utc
from scripts.import_data import read_manifest, run
from tests import samples

DATA = Path(__file__).parents[1] / "data"
START = parse_iso_utc("2026-10-24T12:00:00+02:00")

# Everything but surrogate ids and insertion times.
SNAPSHOT = {
    table: f"""
        SELECT to_jsonb(t) - 'id' - 'patient_id' - 'source_message_id' - 'created_at'
               || jsonb_build_object('pseudonym', p.pseudonym, 'source', s.source_ref)
        FROM {table} t
        LEFT JOIN patients p ON p.id = t.patient_id
        LEFT JOIN source_messages s ON s.id = t.source_message_id
    """
    for table in (
        "medication_orders",
        "medication_administrations",
        "current_medication_orders",
        "current_medication_administrations",
    )
}
SNAPSHOT["source_messages"] = "SELECT to_jsonb(t) - 'id' FROM source_messages t"
SNAPSHOT["patients"] = "SELECT pseudonym FROM patients"


def snapshot(sessions):
    with sessions() as session:
        return {
            name: sorted(str(row[0]) for row in session.execute(text(query)))
            for name, query in SNAPSHOT.items()
        }


def query(sessions, statement):
    with sessions() as session:
        return [tuple(row) for row in session.execute(text(statement))]


def load(sessions, files):
    for ref, minutes, payload in files:
        with sessions.begin() as session:
            received = START + timedelta(minutes=minutes)
            import_message(session, ref, received, payload, samples.KEY)


# A delete received before its original, a redelivery, a FHIR retraction
# and an order stopped without a new version.
FILES = [
    ("hl7/delete.hl7", 0, samples.hl7("M2", sent="20261024082500", action="D")),
    ("hl7/add.hl7", 5, samples.hl7("M1")),
    ("hl7/again.hl7", 9, samples.hl7("M1")),
    ("fhir/2.json", 1, samples.fhir("2", "entered-in-error")),
    ("fhir/1.json", 2, samples.fhir("1", note="rč 000101/0009")),
    ("dasta/1.xml", 3, samples.dasta()),
    ("dasta/2.xml", 4, samples.dasta("2026-10-25T23:00:00+01:00", "ukoncena")),
    ("dasta/3.xml", 6, samples.dasta("2026-10-26T23:00:00+01:00", "ukoncena")),
]


def test_every_order_of_arrival_gives_the_same_result(make_database):
    sessions = make_database()
    load(sessions, FILES)
    expected = snapshot(sessions)
    load(sessions, FILES)  # repeating changes nothing
    assert snapshot(sessions) == expected

    for seed in range(5):
        other = make_database()
        load(other, random.Random(seed).sample(FILES, len(FILES)))
        assert snapshot(other) == expected

    assert query(sessions, "SELECT count(*) FROM patients") == [(1,)]
    assert query(sessions, "SELECT count(*) FROM medication_administrations") == [(4,)]
    assert query(sessions, "SELECT status FROM current_medication_orders") == [("ukoncena",)]
    assert query(
        sessions,
        "SELECT source_system, voided FROM current_medication_administrations ORDER BY 1",
    ) == [("fhir", True), ("hl7", True)]
    assert query(sessions, "SELECT note FROM medication_administrations WHERE note IS NOT NULL") == [
        ("rč [birth number]",)
    ]


def test_update_supersedes_add_in_either_order(make_database):
    files = [
        ("hl7/a.hl7", 0, samples.hl7("M1")),
        ("hl7/u.hl7", 1, samples.hl7("M2", sent="20261024082500", action="U", dose="10")),
    ]
    for order in itertools.permutations(files):
        sessions = make_database()
        load(sessions, order)
        assert query(sessions, "SELECT action, voided FROM current_medication_administrations") == [
            ("U", False)
        ]


@pytest.mark.skipif(not (DATA / "manifest.csv").exists(), reason="data package not present")
def test_data_package_in_arbitrary_order(make_database):
    entries = read_manifest(DATA)
    first = make_database()
    assert run(DATA, entries, samples.KEY, first) == []
    expected = snapshot(first)
    assert run(DATA, entries, samples.KEY, first) == []
    assert snapshot(first) == expected

    for order in (entries[::-1], random.Random(1).sample(entries, len(entries))):
        other = make_database()
        assert run(DATA, order, samples.KEY, other) == []
        assert snapshot(other) == expected
