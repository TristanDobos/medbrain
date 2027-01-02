# MedBrain

A service that imports medication data from three sources (DASTA, HL7 v2.5 and FHIR R4),
answers "what applied at time T, as far as we knew at time K", and answers factual
questions about it with a local language model.

It is a prototype for fictitious data. It has **no authentication**.

## Contents

1. [Installation and execution](#1-installation-and-execution)
2. [Architecture](#2-architecture)
3. [Database design and two-time semantics](#3-database-design-and-two-time-semantics)
4. [Import idempotency and version resolution](#4-import-idempotency-and-version-resolution)
5. [Deduplication rules and limitations](#5-deduplication-rules-and-limitations)
6. [Privacy and security decisions](#6-privacy-and-security-decisions)
7. [LLM choice and validation](#7-llm-choice-and-validation)
8. [Evaluation results and known failures](#8-evaluation-results-and-known-failures)
9. [Scaling to two million messages per day](#9-scaling-to-two-million-messages-per-day)
10. [Unimplemented functionality and priorities](#10-unimplemented-functionality-and-priorities)
11. [How AI tools were used](#11-how-ai-tools-were-used)

## 1. Installation and execution

Tested on macOS with Python 3.14, PostgreSQL 18, Ollama 0.40 and `qwen3:8b`.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

createdb medbrain
cp .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"   # put this in PSEUDONYM_KEY
```

Unpack the data package into `data/`, so that `data/manifest.csv` exists. The folder is
not in git. Then:

```bash
python -m scripts.create_tables
python -m scripts.import_data              # add --shuffle 1 to import in random order
python -m uvicorn app.main:app             # add --port 8001 to use another port
```

- Test UI: <http://localhost:8000>
- API documentation: <http://localhost:8000/docs>

```bash
curl 'http://localhost:8000/patients/8/medications?at=2026-10-24T12:00:00%2B02:00&known_at=2026-10-24T12:00:00%2B02:00'
```

Asking questions also needs Ollama:

```bash
ollama pull qwen3:8b
curl http://localhost:8000/patients/8/ask -H 'Content-Type: application/json' -d '{
  "question": "What dose of warfarin was administered?",
  "at": "2026-10-24T12:00:00+02:00",
  "known_at": "2026-10-24T12:00:00+02:00"
}'
```

`python -m scripts.ask 8` does the same from the terminal.

| Setting in `.env` | Default                                           |
| ----------------- | ------------------------------------------------- |
| `DATABASE_URL`    | `postgresql+psycopg://localhost:5432/medbrain`    |
| `PSEUDONYM_KEY`   | none; required for import, at least 32 characters |
| `OLLAMA_URL`      | `http://localhost:11434`                          |
| `OLLAMA_MODEL`    | `qwen3:8b`                                        |
| `OLLAMA_TIMEOUT`  | `180` seconds                                     |

Tests and evaluation:

```bash
python -m pytest              # needs PostgreSQL, not Ollama
python -m scripts.evaluate    # needs imported data and Ollama
```

Tests create temporary schemas and drop them afterwards. Tests that use the data package
are skipped if `data/` is missing.

`create_tables` does not alter existing tables. After a column change, drop the tables
and views, create them again and reimport.

## 2. Architecture

```mermaid
flowchart LR
    subgraph Sources
        D[DASTA XML<br/>prescriptions]
        H[HL7 v2.5<br/>dispensing box]
        F[FHIR R4<br/>nurse app]
    end
    M[manifest.csv<br/>reception times]

    subgraph Import
        A[Adapters<br/>parse, normalize,<br/>pseudonymize, redact]
        I[Importer<br/>idempotent,<br/>one transaction per file]
    end

    DB[(PostgreSQL<br/>append-only history)]

    subgraph API[FastAPI]
        Q[Bitemporal query<br/>+ HL7/FHIR matching]
        ASK[Ask pipeline<br/>refuse, retrieve,<br/>validate, render]
    end

    LLM[Ollama<br/>local model]
    U[Client / test UI]

    D --> A
    H --> A
    F --> A
    M --> I
    A --> I --> DB
    DB --> Q
    Q --> ASK
    ASK <-->|sanitized facts /<br/>cited IDs| LLM
    U -->|GET medications| Q
    U -->|POST ask| ASK
```

| Path                                   | Role                                          |
| -------------------------------------- | --------------------------------------------- |
| `app/adapters/`                        | one parser per source format                  |
| `app/normalize.py`                     | birth numbers, redaction, codes, doses, time  |
| `app/importer.py`                      | idempotent persistence                        |
| `app/views.py`                         | which version of each record applies          |
| `app/medications.py`, `app/matching.py` | bitemporal query and pairing                 |
| `app/qa/`                              | refusals, facts, model client, validation     |

## 3. Database design and two-time semantics

```mermaid
erDiagram
    patients ||--o{ medication_orders : has
    patients |o--o{ medication_administrations : has
    source_messages ||--o{ medication_orders : reports
    source_messages ||--o{ medication_administrations : reports

    patients {
        int id PK
        string pseudonym UK
    }
    source_messages {
        int id PK
        string source_type
        string source_ref
        string message_id
        timestamptz received_at
    }
    medication_orders {
        int id PK
        string order_id
        int version
        int patient_id FK
        string status
        string sukl_code
        string drug_name
        string dosage
        timestamptz valid_from
        timestamptz valid_to
        timestamptz exported_at
    }
    medication_administrations {
        int id PK
        string source_system
        string administration_id
        int patient_id FK
        string action
        string status
        string sukl_code
        string drug_name
        decimal dose_value
        timestamptz administered_at
        string time_status
        string fingerprint
    }
```

The diagram shows the main columns. `app/models.py` has all of them.

Rows are added, not updated, when a source changes something, so earlier states stay
queryable. The one exception is an identical report delivered twice, where the row is
pointed at the delivery received first.

### The two times

| Time              | Meaning                              | Stored as                                  |
| ----------------- | ------------------------------------ | ------------------------------------------ |
| `at` (valid time) | when something applied or happened   | `valid_from`, `valid_to`, `administered_at` |
| `known_at`        | what the service had received by then | `source_messages.received_at`             |

`GET /patients/{patient_id}/medications?at=T&known_at=K`:

1. Keeps only rows with `received_at <= K`.
2. Picks the applicable version of each record (section 4).
3. Filters by patient. Versions are picked first, so a correction that moves a record to
   another patient removes it from the first one.
4. Returns prescriptions with `valid_from <= T < valid_to`. Without `valid_to`, the
   status must be `platna`.
5. Pairs administrations (section 5), then keeps those in `(T − 24 h, T]`.
6. Adds warnings: ambiguous time, ambiguous match, administrations with no patient.

Source timestamps (`exported_at`, message time, `lastUpdated`) order versions but never
decide what was known. All times are stored and returned in UTC.

### Clock change on 25 October 2026

HL7 times are Prague local time without an offset, so 02:00–03:00 happens twice. If only
one reading is possible given the message or reception time, it is used
(`resolved_by_reception`). Otherwise `administered_at` is empty, `time_status` is
`ambiguous` and both readings are returned. A local time that does not exist is rejected.

## 4. Import idempotency and version resolution

Files can be imported in any order and any number of times with the same result. Each
file is one transaction, so a failed file leaves nothing behind.

| Record          | Identity                                          |
| --------------- | ------------------------------------------------- |
| Source message  | source type and file path                         |
| Order           | order ID, version and source message              |
| Administration  | source system, administration ID and content hash |

- Orders keep one row per export, because DASTA can change a status without raising the
  version.
- For HL7, the content hash leaves out values derived from delivery time, so a redelivery
  is recognised. When two files carry the same content, the one received first is kept as
  its source.
- Manifest order is not used. Reception times come from the manifest itself.

Which version applies is decided at query time, in `app/views.py`, never by import order:

| Source | Order of precedence                                                              |
| ------ | -------------------------------------------------------------------------------- |
| DASTA  | highest version, then latest export, then latest reception                       |
| FHIR   | highest `versionId`, then `lastUpdated`, then latest reception                   |
| HL7    | delete over update over add, then latest message time, then latest reception     |

A correction that arrives before its original therefore still wins. HL7 `D` and FHIR
`entered-in-error` hide a record from queries made after the deletion was received.
Earlier `known_at` values still show it.

Limitations:

- An HL7 add sent after a delete with the same ID stays deleted.
- An order missing from a later DASTA export is not treated as cancelled.
- Parallel importers are not supported. Unique constraints prevent duplicate rows, but
  one of two colliding files fails and must be imported again.

## 5. Deduplication rules and limitations

A dose can be reported twice: by the dispensing box (HL7) and by the nurses' app (FHIR).
Each administration is returned as one event holding one or two reports.

Two reports are paired when all of these hold:

- same patient;
- same SÚKL code, after padding to seven digits;
- one from HL7 and one from FHIR;
- administration times at most five minutes apart (exactly five counts).

Pairing is one-to-one and deterministic: the closest pair is taken first, and ties are
broken by time and source IDs, never by import order or database IDs.

Doses are not part of the rule. When a pair reports different doses (after conversion to
mg), the event has `"conflicts": ["dose"]`. Both reports keep their own dose, time and
source reference, and neither is selected as correct.

Matching happens at query time, on the reports as known at `known_at`. Deleted and
entered-in-error reports are excluded first. A pair is listed if either report falls in
the 24-hour window.

| Field             | Meaning                                                  |
| ----------------- | -------------------------------------------------------- |
| `matched`         | the event has both an HL7 and a FHIR report              |
| `conflicts`       | what the two reports disagree on (currently only `dose`) |
| `ambiguous_match` | another pairing was possible; a person should check      |
| `reports`         | the original reports, each with its source reference     |

### Limitations

A match is a suggestion based on patient, drug and time. It is not proof.

**False matches**

- Two real doses of the same drug within five minutes, one reported only by the box and
  the other only by a nurse, are merged into one event. One dose is then hidden from a
  count of events.
- A wrong patient or drug code in one source can pair it with an unrelated report.
- A merged dose conflict may really be two part-doses (2.5 mg + 2.5 mg, or 5 mg and an
  extra 2.5 mg) and not one disputed dose.

**Ambiguous candidates**

- When reports have more than one possible partner, every report linked to them is marked
  `ambiguous_match` and the response carries an `ambiguous_match` warning.
- Closest-first does not maximise the number of pairs. With HL7 at 0 and 4 minutes and
  FHIR at 3 and 8, it pairs 4 with 3 and leaves 0 and 8 single, although 0–3 and 4–8
  would both be within tolerance.
- An HL7 time in the repeated hour of 25 October is never paired. It is flagged along with
  any FHIR report near either reading, so the same dose can appear twice.

**Missed matches**

- Times more than five minutes apart, for example a nurse recording a dose from memory, a
  wrong device clock, or a time entered with the wrong UTC offset.
- A wrong or substituted SÚKL code, including a different package or a generic of the
  same substance. Active substances are not compared.
- A report without a patient identifier is never matched. It appears only as an
  `unattributed_administrations` warning.
- Two reports from the same source are never merged, even if one is a double entry under a
  new ID.
- Differences in anything other than dose (route, status, order) are not checked.

## 6. Privacy and security decisions

**Identifiers**

- Birth numbers are normalized (with or without slash or spaces) and replaced by an
  HMAC-SHA256 pseudonym before anything is stored. A plain hash would be easy to reverse,
  because the space of birth numbers is small.
- Changing `PSEUDONYM_KEY` splits patients' histories. The key is in `.env`, not in git.
- Names are never read from the sources.
- Raw message bodies are not stored.
- Birth numbers and phone numbers are removed from the two free-text fields: FHIR notes
  and DASTA dosage.
- Import error messages do not repeat rejected values.

**The model**

- It runs locally. `OLLAMA_URL` receives patient facts, so it must stay local. The client
  ignores proxy settings.
- It receives the question (with birth and phone numbers removed) and facts built from a
  fixed list of fields. Notes, patient IDs, message IDs and file names are left out.
- It receives nothing that arrived after `known_at`, including drug names.
- Stored text and the question are treated as data. The model cannot write any text that
  is shown to the user.

**What is not protected**

- No authentication, authorization, audit log or TLS. Anyone who can reach the port can
  read every patient.
- Names typed into free text are not detected.
- Drug names, routes and source record IDs are stored and shown as received.
- The files in `data/` still contain birth numbers.
- Pseudonymized data is still personal data.

## 7. LLM choice and validation

**Model:** `qwen3:8b` through Ollama. It runs on a laptop, supports output constrained by
a JSON schema, and handles English and Czech questions. Other models can be set with
`OLLAMA_MODEL`; no other model has been evaluated. It is called with temperature 0, a
fixed seed and thinking switched off.

**Approach:** the model selects facts. It never writes the answer.

1. Questions about identity or clinical judgment are refused by keyword rules.
2. Facts come from the medications query, so nothing received after `known_at` is used.
3. A drug named in the question narrows the facts, in Python.
4. The model returns a status, the drug name asked about, and fact and source IDs.
5. The response must match a strict schema. An unknown fact or source ID, a source that
   belongs to another fact, or an extra field makes the service abstain.
6. The model's selection only decides between doses and prescriptions. Every fact of that
   kind for the asked drugs is listed, and Python writes each sentence.

`status` is `answered`, `refused`, `insufficient_information` or `abstained`.

Step 6 exists because in an early version the model picked one drug and left out a
warfarin dose conflict.

Drug names come only from prescriptions and box (HL7) reports received by `known_at`. A
code with no name by then is shown as `SUKL …`, and a question naming the drug will not
find it.

## 8. Evaluation results and known failures

Measured on 2 January 2027 on an Apple M4 with 16 GB.

| Check                                 | Result             |
| ------------------------------------- | ------------------ |
| `python -m pytest`                    | 63 passed          |
| `python -m scripts.evaluate`          | 11 of 11, `qwen3:8b` |
| Import of the data package            | 565 of 565 files   |

The tests replace only the HTTP transport to Ollama, so they inspect the exact request
body. They cover import order, repeated imports, `known_at` visibility, corrections and
deletions, time zones, dose conflicts, invented citations and birth numbers.

The evaluation cases are in `eval/questions.json`: factual questions, a dose conflict,
late data, unknown drug, clinical judgment, birth number, and instructions injected in a
note and in a question. Each model case takes a few seconds, up to about 30 for the first.
The set is small and was written alongside the code, so passing it is not evidence of
general safety.

### Known failures

- "How often should warfarin be taken according to the prescription?" is refused as
  clinical judgment, because of the word "should".
- "Was a blood thinner given?" does not recognise the drug class. It lists every drug and
  says that no drug name was recognised.
- "How many doses of warfarin were given?" lists the facts but gives no count.

### Other limitations

- A valid citation shows that a fact is in the data, not that it answers the question.
- The model can wrongly report insufficient information, or wrongly refuse.
- The question's wording does not change the time range: only `at` and `known_at` do.
- Drug recognition uses the first word of the product name. Substance names in other
  spellings and brand names are not recognised.
- The refusal rules are English and Czech keywords and can be phrased around.

## 9. Scaling to two million messages per day

Nothing in this section is implemented.

Two million a day is about 23 messages per second on average. Assume peaks ten times
higher, about 230 per second, and about 700 million rows per year. On the machine above, a
single process imported the 565-file package into an empty schema at about 230 files per
second. That is too small a test to predict behaviour with hundreds of millions of rows.

**PostgreSQL** can stay. The write rate is moderate for one primary with fast disks. The
limits come from the current queries and importer.

**Asynchronous ingestion and queues**

- A thin intake endpoint stamps `received_at`, writes the message to a durable queue (Kafka,
  or RabbitMQ with persistent queues) and acknowledges it.
- Workers parse and write. Partitioning the queue by patient pseudonym keeps one patient's
  messages on one worker.
- Delivery is at least once, which the idempotent import already tolerates.
- Failed messages go to a dead-letter queue with an alert.
- The queue holds identifiers, so pseudonymize before queueing, or encrypt it and keep
  retention short.
- A message that is received but not yet written is missing from answers, and the same
  `known_at` can later return more. Queries need a "complete up to" watermark and should
  reject or flag a later `known_at`.

**Batch inserts**

- Replace the select-then-insert per record with multi-row
  `INSERT ... ON CONFLICT`, a few hundred messages per transaction, and `COPY` for
  backfills. This also makes parallel workers safe.
- Cache pseudonym-to-patient IDs.
- DASTA exports repeat every order each day. Store a row only when an order changed.

**Partitioning**

- Partition the history tables by month of `received_at`, so old partitions can be
  detached and archived.
- PostgreSQL requires the partition key in unique constraints, which would break
  idempotency. Keep the identity keys in a separate unpartitioned table.

**Current state and composite indexes**

The main bottleneck is that a query resolves versions across all records before filtering
by patient. Add a table holding the current version of each record, maintained by the
workers, and hash partition it by patient. Indexes to start with, to be checked with
`EXPLAIN ANALYZE`:

| Index                                                                      | Serves                          |
| -------------------------------------------------------------------------- | ------------------------------- |
| `medication_administrations (patient_id, administered_at DESC)`            | a patient's recent doses        |
| `medication_administrations (source_system, administration_id, source_message_id)` | version resolution      |
| `medication_orders (patient_id, order_id, version DESC, exported_at DESC)` | a patient's latest orders       |
| `source_messages (received_at, id)`                                        | `known_at` filters and archival |

Queries about past knowledge still read history: first find the record IDs the patient has
ever had, then resolve only those. Matching should read only reports near the window
instead of the patient's whole history. Drug names should move to a code table that records
when each name was first received.

**Also needed:** connection pooling (PgBouncer), several API instances, read replicas with
the watermark accounting for replication lag, monitoring of queue depth and lag, and
backups with point-in-time recovery. Model inference scales separately and is far slower
than everything else, so it needs its own queue and hardware.

## 10. Unimplemented functionality and priorities

In order:

1. Authentication, authorization per patient or ward, audit log and TLS.
2. Database migrations (Alembic).
3. A quarantine for files that fail to import. Failures are now only printed.
4. An HTTP or queue intake. Import now reads files listed in a manifest.
5. A current-state table, composite indexes and batched writes (section 9).
6. A proper SÚKL code list with active substances and drug classes. This would fix name
   recognition and allow matching of substituted products.
7. Name detection in free text.
8. A larger evaluation set written independently, run several times and against other
   models.
9. Answers that count and compare.
10. Containers, CI, structured logging and metrics.

## 11. How AI tools were used

**My contribution**

I designed the overall architecture and implemented the core functionality, including the data model, format-specific adapters, importer, bitemporal queries, matching logic, question-answering pipeline and test UI.

I defined the implementation requirements, prioritised tasks and made the key technical decisions, including how to handle historical data, which free-text fields to redact and how to preserve drug names from box reports.

I reviewed and refined the implementation, configured the local environment, tested the application with my own questions and evaluated the results.

**AI assistance**

I used Claude Code (Anthropic) as a development assistant for:

- Discussing implementation approaches and suggesting improvements.
- Code autocompletion and generating individual functions based on my specifications.
- Writing most of the automated tests and assisting with evaluation.
- Helping identify bugs, refactor code and improve documentation.

Testing and evaluation revealed several issues, including incorrect historical queries, omitted dose conflicts, insufficient redaction of birth numbers in DASTA text and unintended exposure of drug names from later messages.

I reviewed the AI-generated contributions and made the final implementation decisions.

The qwen3:8b model is used exclusively at runtime, as described in section 7.
