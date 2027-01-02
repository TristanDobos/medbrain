"""System-wide guarantees. Other tests cover the individual rules."""

import itertools
import json
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.db import Base, get_session
from app.main import app, get_llm
from app.models import Patient
from app.normalize import parse_iso_utc
from scripts.import_data import read_manifest, run
from tests import samples
from tests.test_ask import FakeModel, select as choose
from tests.test_import import DATA, load, query

needs_data = pytest.mark.skipif(
    not (DATA / "manifest.csv").exists(), reason="data package not present"
)
AT = "2026-10-24T12:00:00+02:00"


@pytest.fixture
def client_for():
    def factory(sessions, model=None) -> TestClient:
        def override():
            with sessions() as session:
                yield session

        app.dependency_overrides[get_session] = override
        app.dependency_overrides[get_llm] = lambda: model or FakeModel(choose(("A1", ["S1"])))
        return TestClient(app)

    yield factory
    app.dependency_overrides.clear()


def dump_database(sessions) -> str:
    with sessions() as session:
        return "\n".join(
            str(row[0])
            for table in Base.metadata.sorted_tables
            for row in session.execute(text(f"SELECT to_jsonb(t) FROM {table.name} t"))
        )


def use_api(client, patient_ids, at, known_at) -> str:
    """Every response of every route, for these patients."""
    seen = [client.get("/patients").text]
    for patient_id in patient_ids:
        url = f"/patients/{patient_id}"
        medications = client.get(f"{url}/medications", params={"at": at, "known_at": known_at})
        assert medications.status_code == 200
        seen.append(medications.text)
        for question in ("What was administered?", "Which prescriptions are active?"):
            body = {"question": question, "at": at, "known_at": known_at}
            answer = client.post(f"{url}/ask", json=body)
            assert answer.status_code == 200
            seen.append(answer.text)
    return "\n".join(seen)


def leaked(birth_numbers, haystack: str) -> list[str]:
    """Any spelling: joined, slashed or spaced."""
    return [
        number
        for number in birth_numbers
        if re.search(rf"{number[:6]}\s*/?\s*{number[6:]}", haystack)
    ]


def test_birth_numbers_never_leave_the_import(make_database, client_for):
    number = "0001010009"
    # Also planted in free text, where a source system could put it.
    dasta = samples.dasta().replace(b"1-0-0-0", b"1-0-0-0 rc 000101/0009")
    sessions = make_database()
    load(sessions, [
        ("dasta/1.xml", 0, dasta),
        ("hl7/a.hl7", 0, samples.hl7()),
        ("fhir/1.json", 0, samples.fhir(note="rc 000101 0009, rc 000101/0009")),
    ])
    model = FakeModel(choose(("A1", ["S2"])))
    responses = use_api(client_for(sessions, model), [1], AT, AT)

    assert model.prompts
    for place in (dump_database(sessions), responses, "\n".join(model.prompts)):
        assert leaked([number], place) == []


@needs_data
def test_no_birth_number_of_the_data_package_appears_anywhere(make_database, client_for):
    numbers = set()
    for path in DATA.rglob("*"):
        if path.suffix in (".hl7", ".json", ".xml"):
            found = re.findall(r"(?<!\d)(\d{6})\s*/?\s*(\d{4})(?!\d)", path.read_text("utf-8"))
            numbers.update(a + b for a, b in found)
    assert len(numbers) >= 12

    sessions = make_database()
    assert run(DATA, read_manifest(DATA), samples.KEY, sessions) == []
    with sessions() as session:
        ids = list(session.scalars(select(Patient.id)))
    model = FakeModel(choose())
    now = "2026-10-27T00:00:00+01:00"
    responses = use_api(client_for(sessions, model), ids, now, now)

    assert model.prompts
    for place in (dump_database(sessions), responses, "\n".join(model.prompts)):
        assert leaked(numbers, place) == []


def test_model_payload_is_unaffected_by_future_messages(make_database, client_for):
    """Byte for byte what a system that never received them would send."""
    known = [("dasta/1.xml", 0, samples.dasta()), ("hl7/a.hl7", 0, samples.hl7("M1", dose="5"))]
    future = [
        ("hl7/u.hl7", 60, samples.hl7("M2", sent="20261024090000", action="U", dose="7")),
        ("fhir/1.json", 60, samples.fhir(dose="0.0025")),
        ("hl7/b.hl7", 60, samples.hl7("M3", box="BOX-2", at="20261024100000")),
        ("dasta/2.xml", 60, samples.dasta("2026-10-25T23:00:00+01:00", "ukoncena")),
    ]
    prompts = []
    for files in (known, known + future):
        sessions = make_database()
        load(sessions, files)
        model = FakeModel(choose(("A1", ["S2"])))
        use_api(client_for(sessions, model), [1], AT, AT)  # AT is before minute 60
        prompts.append(model.prompts)
    assert prompts[0] == prompts[1] != []


@pytest.mark.parametrize(
    "original, correction",
    [
        (samples.hl7("M1"), samples.hl7("M2", sent="20261024083000", action="U", dose="10")),
        (samples.fhir("1"), samples.fhir("2", dose="0.010")),
    ],
    ids=["hl7", "fhir"],
)
def test_correction_received_before_its_original(make_database, client_for, original, correction):
    folder = "hl7" if original.startswith(b"MSH") else "fhir"
    sessions = make_database()
    load(sessions, [(f"{folder}/correction", 0, correction), (f"{folder}/original", 60, original)])
    client = client_for(sessions)
    # Before and after the original turns up, the correction stands.
    for known_at in (AT, "2026-10-24T14:00:00+02:00"):
        body = client.get("/patients/1/medications", params={"at": AT, "known_at": known_at}).json()
        (event,) = body["administrations"]
        (report,) = event["reports"]
        assert (report["dose_value"], report["source"]["ref"]) == (
            "10.0000",
            f"{folder}/correction",
        )


def test_deleted_dose_is_still_visible_in_the_past_in_any_import_order(make_database, client_for):
    files = [
        ("hl7/add", 0, samples.hl7("M1")),
        ("hl7/delete", 60, samples.hl7("M2", sent="20261024090000", action="D")),
    ]
    for order in itertools.permutations(files):
        sessions = make_database()
        load(sessions, order)
        client = client_for(sessions)

        def doses(known_at):
            params = {"at": AT, "known_at": known_at}
            return client.get("/patients/1/medications", params=params).json()["administrations"]

        assert len(doses(AT)) == 1  # 12:00, before the deletion arrived at 13:00
        assert doses("2026-10-24T13:00:00+02:00") == []
        assert query(sessions, "SELECT count(*) FROM medication_administrations") == [(2,)]


def test_all_formats_store_the_same_instant_as_utc(make_database):
    """08:05 in Prague, written three ways, and again after the clocks change."""
    sessions = make_database()
    winter = samples.hl7("M2", sent="20261026080600", at="20261026080500", box="BOX-2")
    load(sessions, [
        ("hl7/summer", 0, samples.hl7()),                              # local, no offset
        ("fhir/z", 0, samples.fhir(at="2026-10-24T06:05:00Z")),        # UTC
        ("dasta/1", 0, samples.dasta()),                               # +02:00
        ("hl7/winter", 4000, winter),
    ])
    assert query(
        sessions,
        "SELECT to_char(administered_at, 'DD HH24:MI TZH') FROM medication_administrations "
        "ORDER BY administered_at, source_system",
    ) == [("24 06:05 +00",), ("24 06:05 +00",), ("26 07:05 +00",)]
    assert query(sessions, "SELECT valid_from FROM medication_orders") == [
        (parse_iso_utc("2026-10-20T06:00:00+00:00"),)
    ]


@pytest.mark.parametrize("first_dose, later_dose", [("10", "20"), ("20", "10")])
def test_updates_with_the_same_message_time_go_by_reception(make_database, first_dose, later_dose):
    update = dict(sent="20261024083000", action="U")
    files = [
        ("hl7/first", 0, samples.hl7("M2", dose=first_dose, **update)),
        ("hl7/later", 60, samples.hl7("M3", dose=later_dose, **update)),
    ]
    for order in itertools.permutations(files):
        sessions = make_database()
        load(sessions, order)
        assert query(
            sessions, "SELECT dose_value::int FROM current_medication_administrations"
        ) == [(int(later_dose),)]
