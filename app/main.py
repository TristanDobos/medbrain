from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from app.db import get_session
from app.medications import medications
from app.models import Patient
from app.schemas import Medications

app = FastAPI(
    title="MedBrain",
    version="0.1.0",
)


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
    if session.get(Patient, patient_id) is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    return medications(session, patient_id, at, known_at)
