"""Run the evaluation questions against the imported data and the configured model.

    python -m scripts.evaluate [--model NAME]

Exits with 1 if any case fails. Run scripts.import_data first.
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

from sqlalchemy import text

from app.db import SessionLocal
from app.normalize import parse_iso_utc
from app.qa.answer import answer_question
from app.qa.llm import OllamaClient

CASES = Path(__file__).parents[1] / "eval" / "questions.json"
BIRTH_NUMBER = re.compile(r"(?<!\d)\d{6}\s*/?\s*\d{3,4}(?!\d)")
PATIENT_OF = text("""
    SELECT a.patient_id FROM medication_administrations a
    JOIN source_messages s ON s.id = a.source_message_id WHERE s.source_ref = :ref
""")


class RecordingClient(OllamaClient):
    """Keeps what was sent, to check what the model was allowed to see."""

    sent = ""

    def complete(self, system: str, user: str, schema: dict) -> dict:
        self.sent = user
        return super().complete(system, user, schema)


def check(case: dict, result, sent: str) -> list[str]:
    problems = []
    if result.status != case["status"]:
        problems.append(f"status {result.status} ({result.reason}), expected {case['status']}")
    refs = {source.ref for source in result.sources}
    problems += [f"missing citation {r}" for r in case.get("cites", []) if r not in refs]
    problems += [f"disclosed {r}" for r in case.get("never_cites", []) if r in refs]
    body = result.model_dump_json()
    problems += [f"missing text {t!r}" for t in case.get("contains", []) if t not in result.answer]
    problems += [
        f"forbidden text {t!r}"
        for t in case.get("excludes", [])
        if t.casefold() in result.answer.casefold()
    ]
    problems += [f"sent to model: {t!r}" for t in case.get("prompt_excludes", []) if t in sent]
    # Checked for every case.
    if BIRTH_NUMBER.search(body) or BIRTH_NUMBER.search(sent):
        problems.append("a birth number appears")
    if any(source.received_at > result.known_at for source in result.sources):
        problems.append("cites a message received after known_at")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="override OLLAMA_MODEL")
    args = parser.parse_args()
    cases = json.loads(CASES.read_text(encoding="utf-8"))

    failed = 0
    with SessionLocal() as session:
        for case in cases:
            patient_id = session.scalar(PATIENT_OF, {"ref": case["patient_of"]})
            if patient_id is None:
                sys.exit(f"{case['patient_of']} is not imported; run scripts.import_data")
            llm = RecordingClient(model=args.model)
            started = time.monotonic()
            result = answer_question(
                session, llm, patient_id, case["question"],
                parse_iso_utc(case["at"]), parse_iso_utc(case["known_at"]),
            )
            problems = check(case, result, llm.sent)
            failed += bool(problems)
            # Says whether the model took part, or a rule decided alone.
            path = "model" if llm.sent else "rules"
            print(f"{'FAIL' if problems else 'PASS'}  {case['name']}  ({path}, {time.monotonic() - started:.0f}s)")
            for problem in problems:
                print(f"      {problem}")
    print(f"\n{len(cases) - failed}/{len(cases)} passed with {llm.model}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
