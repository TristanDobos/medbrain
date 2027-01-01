from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.normalize import (
    normalize_birth_number,
    normalize_dose,
    normalize_sukl,
    pseudonymize,
    redact,
    resolve_local,
)
from tests.samples import KEY

FORMS = ["000101/0009", "000101 / 0009", "0001010009", "000101 0009"]


def test_birth_number_forms_share_a_pseudonym():
    assert len({pseudonymize(form, KEY) for form in FORMS}) == 1
    assert pseudonymize(FORMS[0], KEY) != pseudonymize(FORMS[0], b"another-key")


def test_invalid_birth_number_is_rejected_without_echoing_it():
    with pytest.raises(ValueError) as error:
        normalize_birth_number("12345")
    assert "12345" not in str(error.value)


@pytest.mark.parametrize("number", FORMS + ["000101009"])
def test_redaction_removes_birth_numbers(number):
    assert redact(f"rč {number}.") == "rč [birth number]."


def test_redaction_removes_phone_numbers_and_keeps_doses():
    assert redact("tel. +420 604 123 456, 1000 mg v 18:05") == "tel. [phone], 1000 mg v 18:05"


def test_sukl_and_dose():
    assert normalize_sukl("94114") == "0094114"
    assert normalize_dose(Decimal("0.005"), "g") == (Decimal("5.0000"), "mg")
    with pytest.raises(ValueError):
        normalize_sukl("12345678")


def utc(day, hour, minute):
    return datetime(2026, 10, day, hour, minute, tzinfo=UTC)


def test_repeated_hour():
    local = "20261025023000"  # 00:30 UTC (summer) or 01:30 UTC (winter)
    assert resolve_local(local, utc(25, 0, 39)) == (utc(25, 0, 30), "resolved_by_reception")
    assert resolve_local(local, utc(25, 1, 41)) == (None, "ambiguous")


def test_ordinary_and_missing_local_times():
    assert resolve_local("20261024080500", utc(24, 7, 0)) == (utc(24, 6, 5), "exact")
    assert resolve_local("20261025080500", utc(25, 8, 0)) == (utc(25, 7, 5), "exact")
    with pytest.raises(ValueError):
        resolve_local("20260329023000", utc(25, 0, 0))
