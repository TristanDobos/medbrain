"""Ask about one patient's medications, using the same checks as the API.

    python -m scripts.ask PATIENT_ID [--at T] [--known-at K]

T and K are ISO 8601 times with an offset. Needs Ollama running locally.
"""

import argparse

from app.db import SessionLocal
from app.models import Patient
from app.normalize import parse_iso_utc
from app.qa.answer import answer_question
from app.qa.llm import OllamaClient


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("patient_id", type=int)
    parser.add_argument("--at", type=parse_iso_utc, default="2026-10-24T12:00:00+02:00")
    parser.add_argument("--known-at", type=parse_iso_utc, default="2026-10-28T00:00:00+01:00")
    args = parser.parse_args()

    llm = OllamaClient()
    with SessionLocal() as session:
        if session.get(Patient, args.patient_id) is None:
            parser.error("patient not found")
        print(f"Patient {args.patient_id}. Each question stands alone. Ctrl+D quits.")
        while True:
            try:
                question = input("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if question:
                result = answer_question(
                    session, llm, args.patient_id, question, args.at, args.known_at
                )
                print(f"[{result.status}] {result.answer}")
                for source in result.sources:
                    print(f"  {source.source_id} = {source.ref}")


if __name__ == "__main__":
    main()
