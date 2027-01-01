from fastapi.testclient import TestClient

from app.db import get_session
from app.main import app
from tests import samples
from tests.test_import import load


def test_page_and_patient_list_expose_no_identifiers(make_database):
    sessions = make_database()
    load(sessions, [("dasta/1.xml", 0, samples.dasta())])

    def override():
        with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = override
    try:
        client = TestClient(app)
        assert "MedBrain" in client.get("/").text
        assert client.get("/patients").json() == {
            "patients": [{"id": 1}],
            "drug_names": {"0094114": "DRUG"},
        }
    finally:
        app.dependency_overrides.clear()
