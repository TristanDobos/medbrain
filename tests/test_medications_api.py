from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import get_session
from app.main import app
from app.models import Patient
from app.normalize import parse_iso_utc
from scripts.import_data import read_manifest, run
from tests import samples
from tests.test_import import DATA, START, load


@pytest.fixture
def client_for():
    def factory(sessions) -> TestClient:
        def override():
            with sessions() as session:
                yield session

        app.dependency_overrides[get_session] = override
        return TestClient(app)

    yield factory
    app.dependency_overrides.clear()


def ask(client, at, known_at, patient_id=1):
    response = client.get(
        f"/patients/{patient_id}/medications", params={"at": at, "known_at": known_at}
    )
    assert response.status_code == 200, response.text
    return response.json()


def received(minutes):
    return (START + timedelta(minutes=minutes)).isoformat()


AT = "2026-10-24T12:00:00+02:00"


def box_ids(body):
    return [r["administration_id"] for e in body["administrations"] for r in e["reports"]]


def test_late_arrival_changes_only_later_knowledge(make_database, client_for):
    """A dose given at 08:05 reaches us hours later."""
    sessions = make_database()
    load(sessions, [("hl7/early.hl7", -200, samples.hl7("M1", box="BOX-1"))])
    client = client_for(sessions)
    before = ask(client, AT, received(0))

    late = samples.hl7("M2", sent="20261024090500", at="20261024090000", box="BOX-2")
    load(sessions, [("hl7/late.hl7", 60, late)])

    # The past answer is unchanged, to the byte.
    assert ask(client, AT, received(0)) == before
    assert box_ids(before) == ["BOX-1"]
    after = ask(client, AT, received(60))  # the cut-off includes its own instant
    assert box_ids(after) == ["BOX-1", "BOX-2"]
    assert after["administrations"][1]["reports"][0]["source"] == {
        "type": "hl7",
        "ref": "hl7/late.hl7",
        "message_id": "M2",
        "received_at": "2026-10-24T11:00:00Z",
    }


def test_late_corrections_and_order_changes(make_database, client_for):
    sessions = make_database()
    load(sessions, [
        ("dasta/1.xml", 0, samples.dasta()),
        ("fhir/1.json", 0, samples.fhir("1")),
        ("hl7/add.hl7", 0, samples.hl7("M1")),
        ("fhir/2.json", 100, samples.fhir("2", "entered-in-error")),
        ("hl7/delete.hl7", 100, samples.hl7("M2", sent="20261024130000", action="D")),
        ("dasta/2.xml", 100, samples.dasta("2026-10-25T23:00:00+01:00", "ukoncena")),
    ])
    client = client_for(sessions)
    before, after = ask(client, AT, received(50)), ask(client, AT, received(100))
    (pair,) = before["administrations"]  # the box and nurse reports of one dose
    assert pair["matched"] and len(pair["reports"]) == 2
    assert after["administrations"] == []
    assert before["prescriptions"][0]["status"] == "platna"
    assert before["prescriptions"][0]["source"]["ref"] == "dasta/1.xml"
    # Stopped without an end date, so it no longer counts.
    assert after["prescriptions"] == []
    assert ask(client, AT, received(-1))["prescriptions"] == []


def test_late_second_report_becomes_a_dose_conflict(make_database, client_for):
    sessions = make_database()
    load(sessions, [
        ("hl7/a.hl7", 0, samples.hl7("M1", dose="5")),
        # 08:07 local against 08:05, reporting half the dose, received later.
        ("fhir/1.json", 60, samples.fhir("1", dose="0.0025", at="2026-10-24T06:07:00Z")),
    ])
    client = client_for(sessions)

    (alone,) = ask(client, AT, received(0))["administrations"]
    assert not alone["matched"] and alone["conflicts"] == []

    (pair,) = ask(client, AT, received(60))["administrations"]
    assert pair["matched"] and pair["conflicts"] == ["dose"] and not pair["ambiguous_match"]
    assert [(r["source_system"], r["dose_value"], r["source"]["ref"]) for r in pair["reports"]] == [
        ("hl7", "5.0000", "hl7/a.hl7"),
        ("fhir", "2.5000", "fhir/1.json"),
    ]
    assert "dose_value" not in pair  # neither value is selected

    # The window ends between the two times: the pair stays whole.
    (edge,) = ask(client, "2026-10-24T06:06:00Z", received(60))["administrations"]
    assert edge == pair


def test_window_and_ambiguous_time(make_database, client_for):
    sessions = make_database()
    ambiguous = samples.hl7("M1", sent="20261025023900", at="20261025023000")
    load(sessions, [("hl7/a.hl7", 2000, ambiguous)])
    client = client_for(sessions)

    # 02:30 local is 00:30 or 01:30 UTC.
    result = ask(client, "2026-10-25T00:45:00Z", received(3000))
    (event,) = result["administrations"]
    (dose,) = event["reports"]
    assert dose["administered_at"] is None and len(dose["administered_at_candidates"]) == 2
    assert [w["code"] for w in result["warnings"]] == ["ambiguous_time"]
    for at in ("2026-10-25T00:29:00Z", "2026-10-26T01:30:00Z"):
        assert ask(client, at, received(3000))["administrations"] == []


def test_invalid_requests(make_database, client_for):
    client = client_for(make_database())
    url = "/patients/1/medications"
    assert client.get(url, params={"at": AT, "known_at": AT}).status_code == 404
    assert client.get(url, params={"at": AT}).status_code == 422
    naive = {"at": "2026-10-24T12:00:00", "known_at": AT}
    assert client.get(url, params=naive).status_code == 422


@pytest.mark.skipif(not (DATA / "manifest.csv").exists(), reason="data package not present")
def test_past_answers_equal_a_database_that_never_saw_later_files(make_database, client_for):
    entries = read_manifest(DATA)
    full = make_database()
    assert run(DATA, entries, samples.KEY, full) == []

    def patients(sessions):
        with sessions() as session:
            return {p.pseudonym: p.id for p in session.scalars(select(Patient))}

    def answers(sessions, cutoff, ids):
        client = client_for(sessions)
        result = {}
        for pseudonym, patient_id in ids.items():
            body = ask(client, cutoff, cutoff, patient_id)
            del body["patient_id"]
            result[pseudonym] = body
        return result

    for cutoff in ("2026-10-24T20:00:00Z", "2026-10-25T01:00:00Z", "2026-10-26T12:00:00Z"):
        then = make_database()
        known = [e for e in entries if e[1] <= parse_iso_utc(cutoff)]
        assert run(DATA, known, samples.KEY, then) == []
        ids_then, ids_full = patients(then), patients(full)
        same_patients = {key: ids_full[key] for key in ids_then}
        assert answers(full, cutoff, same_patients) == answers(then, cutoff, ids_then)
