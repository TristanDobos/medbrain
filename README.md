# MedBrain

## Test UI

```bash
python -m uvicorn app.main:app
```

Then open <http://localhost:8000>. For local testing only: there is no authentication.

## Deduplication and conflicts

A dose can be reported twice: by the dispensing box (HL7) and by the nurses' app
(FHIR). `GET /patients/{patient_id}/medications` returns each administration as one
event holding one or two reports.

### Matching rule

Two reports are paired when all of these hold:

- same patient;
- same SÚKL code, after padding to seven digits;
- one from HL7 and one from FHIR;
- administration times at most five minutes apart (exactly five counts).

Pairing is one-to-one and deterministic: the closest pair is taken first, and ties are
broken by time and source IDs, never by import order or database IDs.

Doses are not part of the rule. When a pair reports different doses (after conversion
to mg), the event has `"conflicts": ["dose"]`. Both reports keep their own dose, time
and source reference, and neither is selected as correct.

Matching happens at query time, on the reports as known at `known_at`. Deleted and
entered-in-error reports are excluded first. A pair is listed if either report falls in
the 24-hour window.

### Response fields

| Field | Meaning |
| --- | --- |
| `matched` | the event has both an HL7 and a FHIR report |
| `conflicts` | what the two reports disagree on (currently only `dose`) |
| `ambiguous_match` | another pairing was possible; a person should check |
| `reports` | the original reports, each with its source reference |

## Limitations

A match is a suggestion based on patient, drug and time. It is not proof.

### False matches

- Two real doses of the same drug within five minutes, one reported only by the box and
  the other only by a nurse, are merged into one event. One dose is then hidden from a
  count of events.
- A wrong patient or drug code in one source can pair it with an unrelated report.
- A merged dose conflict may really be two part-doses (2.5 mg + 2.5 mg, or 5 mg and an
  extra 2.5 mg) and not one disputed dose.

### Ambiguous candidates

- When reports have more than one possible partner, every report linked to them is
  marked `ambiguous_match` and the response carries an `ambiguous_match` warning.
- Closest-first does not maximise the number of pairs. With HL7 at 0 and 4 minutes and
  FHIR at 3 and 8, it pairs 4 with 3 and leaves 0 and 8 single, although 0–3 and 4–8
  would both be within tolerance.
- An HL7 time in the repeated hour of 25 October (no UTC time stored) is never paired.
  It is flagged along with any FHIR report near either reading, so the same dose can
  appear twice.

### Missed matches

- Times more than five minutes apart, for example a nurse recording a dose from memory,
  a wrong device clock, or a time entered with the wrong UTC offset.
- A wrong or substituted SÚKL code, including a different package or a generic of the
  same substance. Active substances are not compared.
- A report without a patient identifier is never matched. It appears only as an
  `unattributed_administrations` warning.
- Two reports from the same source are never merged, even if one is a double entry
  under a new ID.
- Differences in anything other than dose (route, status, order) are not checked.

## Asking questions

`POST /patients/{patient_id}/ask` answers factual questions with a local
[Ollama](https://ollama.com) model.

```bash
ollama pull qwen3:8b
python -m uvicorn app.main:app
curl http://localhost:8000/patients/8/ask -H 'Content-Type: application/json' -d '{
  "question": "What dose of warfarin was administered?",
  "at": "2026-10-24T12:00:00+02:00",
  "known_at": "2026-10-24T12:00:00+02:00"
}'
```

`OLLAMA_URL`, `OLLAMA_MODEL` and `OLLAMA_TIMEOUT` can be set in `.env`. Patient facts
are sent to `OLLAMA_URL`, so keep it local.

### What the model does and does not do

1. Questions about identity or clinical judgment are refused by keyword rules.
2. Facts come from the medications query, so nothing received after `known_at` is used.
3. A drug named in the question narrows the facts, in Python.
4. The model receives the question and those facts, without notes, patient IDs or file
   names. It returns a status and fact and source IDs, and no answer text.
5. Any unknown ID, mismatched source or extra field makes the service abstain.
6. The model's selection only decides between doses and prescriptions. Every fact of
   that kind for the asked drugs is listed, and Python writes each sentence.

Drug names come only from prescriptions and box (HL7) reports received by `known_at`.
A code with no name by then is shown as `SUKL …`, and a question naming the drug will
not find it.

`status` is `answered`, `refused`, `insufficient_information` or `abstained`.

### Limitations

- A valid citation shows that a fact is in the data, not that it answers the question.
- Answers list facts. They do not count, compare or give yes or no.
- The model can wrongly report insufficient information, or wrongly refuse.
- The question's wording does not change the time range: only `at` and `known_at` do.
- Drug recognition uses the first word of the product name. Substance names in other
  spellings, brand names and classes ("blood thinner") are not recognised.
- The refusal rules are English and Czech keywords and can be phrased around.
- Drug names and dosage text come from the source systems and are shown as received.
- There is no authentication.

## Evaluation

With Ollama running and the data imported:

```bash
python -m scripts.evaluate                    # or: --model another-model
```

The cases are in `eval/questions.json`. Each also checks that no birth number appears
and that nothing received after `known_at` is cited. The set is small and was written
alongside the code, so passing it is not evidence of general safety.

`python -m pytest` tests the checks around the model without needing Ollama.
