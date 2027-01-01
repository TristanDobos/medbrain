from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import AwareDatetime
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.medications import medications
from app.models import MedicationOrder, Patient
from app.qa.answer import answer_question
from app.qa.llm import OllamaClient
from app.schemas import Answer, Medications, Question

app = FastAPI(
    title="MedBrain",
    version="0.1.0",
)


def get_llm() -> OllamaClient:
    return OllamaClient()


def require_patient(session: Session, patient_id: int) -> None:
    if session.get(Patient, patient_id) is None:
        raise HTTPException(status_code=404, detail="Patient not found")


UI = Path(__file__).parent / "ui" / "index.html"


@app.get("/", include_in_schema=False)
def ui():
    return FileResponse(UI)


@app.get("/patients")
def patients(session: Annotated[Session, Depends(get_session)]):
    """Patient numbers and the drug code list, for the test UI. No identifiers."""
    codes = select(MedicationOrder.sukl_code, MedicationOrder.drug_name).distinct()
    return {
        "patients": [{"id": i} for i in session.scalars(select(Patient.id).order_by(Patient.id))],
        "drug_names": dict(session.execute(codes).all()),
    }


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/patients/{patient_id}/medications", response_model=Medications)
def patient_medications(
    patient_id: int,
    at: Annotated[AwareDatetime, Query(description="Moment the medication applies to")],
    known_at: Annotated[AwareDatetime, Query(description="Use only data received by then")],
    session: Annotated[Session, Depends(get_session)],
):
    require_patient(session, patient_id)
    return medications(session, patient_id, at, known_at)


@app.post("/patients/{patient_id}/ask", response_model=Answer)
def ask_about_patient(
    patient_id: int,
    body: Question,
    session: Annotated[Session, Depends(get_session)],
    llm: Annotated[OllamaClient, Depends(get_llm)],
):
    require_patient(session, patient_id)
    return answer_question(session, llm, patient_id, body.question, body.at, body.known_at)
