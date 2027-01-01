"""Shared normalization and privacy utilities for all source adapters.

Error messages never include the rejected value: it may be a personal identifier.
"""

import hashlib
import hmac
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

HOSPITAL_TZ = ZoneInfo("Europe/Prague")
# Allowed difference between the sender's clock and ours.
CLOCK_SKEW = timedelta(minutes=5)

# Six digits, optional space and/or slash, three or four digits.
_BIRTH_NUMBER = re.compile(r"(?<!\d)\d{6}\s*/?\s*\d{3,4}(?!\d)")
_PHONE = re.compile(r"(?<!\d)(?:\+420[\s.-]?)?\d{3}[\s.-]\d{3}[\s.-]\d{3}(?!\d)")
_TO_MG = {"g": Decimal(1000), "mg": Decimal(1), "ug": Decimal("0.001")}


def normalize_birth_number(value: str) -> str:
    digits = re.sub(r"[\s/]", "", value or "")
    if not re.fullmatch(r"[0-9]{9,10}", digits):
        raise ValueError("birth number is not 9 or 10 digits")
    return digits


def pseudonymize(birth_number: str, key: bytes) -> str:
    digits = normalize_birth_number(birth_number)
    return hmac.new(key, digits.encode(), hashlib.sha256).hexdigest()


def redact(text: str) -> str:
    """Remove birth numbers and phone numbers. Names in free text are NOT detected."""
    return _PHONE.sub("[phone]", _BIRTH_NUMBER.sub("[birth number]", text))


def normalize_sukl(value: str) -> str:
    code = (value or "").strip()
    if not re.fullmatch(r"[0-9]{1,7}", code):
        raise ValueError("SUKL code is not 1 to 7 digits")
    return code.zfill(7)


def normalize_dose(value: Decimal, unit: str) -> tuple[Decimal, str]:
    """Express mass doses in mg; leave other units as they are."""
    if unit in _TO_MG:
        value, unit = value * _TO_MG[unit], "mg"
    # Fixed scale, so that equal doses always look the same.
    return value.quantize(Decimal("0.0001")), unit


def parse_iso_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("timestamp has no UTC offset")
    return parsed.astimezone(UTC)


def local_candidates(value: str) -> list[datetime]:
    """All UTC instants a local HL7 timestamp can mean: two in the repeated hour."""
    naive = datetime.strptime(value, "%Y%m%d%H%M%S")
    candidates = set()
    for fold in (0, 1):
        utc = naive.replace(tzinfo=HOSPITAL_TZ, fold=fold).astimezone(UTC)
        if utc.astimezone(HOSPITAL_TZ).replace(tzinfo=None) == naive:
            candidates.add(utc)
    if not candidates:
        raise ValueError("local time does not exist (clocks moved forward)")
    return sorted(candidates)


def resolve_local(value: str, not_after: datetime) -> tuple[datetime | None, str]:
    """Convert an HL7 local timestamp (YYYYMMDDHHMMSS) to UTC.

    `not_after` is a moment by which the event must already have happened, such as
    the reception time. It is the only evidence used to settle a repeated hour.

    Returns (utc, "exact"), (utc, "resolved_by_reception") or (None, "ambiguous").
    """
    candidates = local_candidates(value)
    if len(candidates) == 1:
        return candidates[0], "exact"
    possible = [c for c in candidates if c <= not_after + CLOCK_SKEW]
    if len(possible) == 1:
        return possible[0], "resolved_by_reception"
    return None, "ambiguous"
