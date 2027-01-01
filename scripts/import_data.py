"""Import every file listed in the manifest. Safe to run repeatedly.

    python -m scripts.import_data [--data DIR] [--shuffle SEED]
"""

import argparse
import csv
import random
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db import SessionLocal
from app.importer import import_message
from app.normalize import parse_iso_utc


def read_manifest(data_dir: Path) -> list[tuple[str, datetime]]:
    with open(data_dir / "manifest.csv", encoding="utf-8-sig", newline="") as handle:
        rows = csv.DictReader(handle, delimiter=";")
        return [(row["soubor"], parse_iso_utc(row["prijato"])) for row in rows]


def run(
    data_dir: Path, entries: list[tuple[str, datetime]], key: bytes, sessions: sessionmaker
) -> list[str]:
    """Import each file in its own transaction and return the failures."""
    failures = []
    for source_ref, received_at in entries:
        try:
            path = (data_dir / source_ref).resolve()
            if not path.is_relative_to(data_dir.resolve()):
                raise ValueError("path leaves the data directory")
            with sessions.begin() as session:
                import_message(session, source_ref, received_at, path.read_bytes(), key)
        except ValueError as error:
            # Our own messages carry no values; library ones might.
            reason = str(error) if type(error) is ValueError else type(error).__name__
            failures.append(f"{source_ref}: {reason}")
        except Exception as error:
            failures.append(f"{source_ref}: {type(error).__name__}")
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--shuffle", type=int, metavar="SEED", help="import in random order")
    args = parser.parse_args()

    key = settings.pseudonym_key.get_secret_value().encode() if settings.pseudonym_key else b""
    if len(key) < 32:
        sys.exit("PSEUDONYM_KEY must be set in .env and be at least 32 characters")

    entries = read_manifest(args.data)
    if args.shuffle is not None:
        random.Random(args.shuffle).shuffle(entries)
    failures = run(args.data, entries, key, SessionLocal)
    print(f"Imported {len(entries) - len(failures)} of {len(entries)} files")
    for failure in failures:
        print("FAILED", failure)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
