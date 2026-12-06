"""Tests for shared date and monetary parsing."""

from __future__ import annotations

import pytest

from app.pipeline.parsing import find_date, find_money, normalise_date, parse_amount


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("$1,234.56", 1234.56),
        ("USD 1,234.56", 1234.56),
        ("1,234", 1234.0),
        ("(45.00)", -45.0),
        ("-12.50", -12.5),
        (" 1200 ", 1200.0),
        ("€ 99,00", 99.0),
        ("1.234,56", 1234.56),
        ("1,23,456", 123456.0),
        ("Rs. 1,23,456.50", 123456.5),
        ("₹1,960", 1960.0),
        (0, 0.0),
        (12.345, 12.35),
    ],
)
def test_parse_amount_accepts_supported_formats(raw: object, expected: float) -> None:
    assert parse_amount(raw) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "raw",
    ["", "12abc", "20%", "1O0", "1,2,3", "n/a", None],
)
def test_parse_amount_rejects_invalid_values(raw: object) -> None:
    assert parse_amount(raw) is None  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-05-14", "2026-05-14"),
        ("05/14/2026", "2026-05-14"),
        ("14/05/2026", "2026-05-14"),
        ("May 14, 2026", "2026-05-14"),
        ("31/12/2025", "2025-12-31"),
    ],
)
def test_normalise_date_accepts_common_formats(raw: str, expected: str) -> None:
    assert normalise_date(raw) == expected


def test_normalise_date_rejects_impossible_dates() -> None:
    assert normalise_date("31/02/2026") is None
    assert normalise_date("not a date") is None


def test_find_date_and_money_return_spans() -> None:
    date_match = find_date("Issued 05/14/2026 by ACME")
    assert date_match is not None
    assert date_match.value == "2026-05-14"
    assert date_match.start == 7

    money_match = find_money("Total due: $1,432.10")
    assert money_match is not None
    assert money_match.amount == 1432.10


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("VAT 20% 200.00", 200.0),
        ("GST 18 % Rs. 342.00", 342.0),
        ("CGST @ 9% 171.00", 171.0),
    ],
)
def test_find_money_keeps_amount_after_percentage(text: str, expected: float) -> None:
    match = find_money(text)
    assert match is not None
    assert match.amount == expected


def test_find_money_ignores_bare_percentage() -> None:
    assert find_money("Discount 10%") is None


def test_ambiguous_dates_follow_configured_order() -> None:
    assert normalise_date("03/12/22", order="DMY") == "2022-12-03"
    assert normalise_date("03/12/22", order="MDY") == "2022-03-12"
    # Unambiguous dates are unaffected by the preference.
    assert normalise_date("13/12/2022", order="MDY") == "2022-12-13"
    assert normalise_date("12/13/2022", order="DMY") == "2022-12-13"
