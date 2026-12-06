"""Shared parsing helpers for dates, monetary values, and field cleanup.

The functions are deterministic and dependency-free so that both the extractor
and validator apply exactly the same interpretation rules.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime

_MONTH_PATTERN = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)"
)

DATE_RE = re.compile(
    rf"\b(?:"
    rf"\d{{4}}[-/.]\d{{1,2}}[-/.]\d{{1,2}}"
    rf"|\d{{1,2}}[-/.]\d{{1,2}}[-/.]\d{{2,4}}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH_PATTERN}\.?,?\s+\d{{4}}"
    rf"|{_MONTH_PATTERN}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"
    rf")\b",
    flags=re.IGNORECASE,
)

MONEY_RE = re.compile(
    r"(?<![\w.,])"
    r"(?:(?:USD|EUR|GBP|CAD|AUD|INR|JPY|Rs\.?)\s*)?"
    r"(?:[$€£¥₹]\s*)?"
    r"(\(?-?\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d{1,2})?\)?"  # Indian 1,23,456.00
    r"|\(?-?\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?\)?"
    r"|\(?-?\d+(?:\.\d{1,2})?\)?)"
    r"(?![\w%])",
    flags=re.IGNORECASE,
)

_ORDINAL_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\b", flags=re.IGNORECASE)
_CURRENCY_CODE_RE = re.compile(
    r"\b(?:USD|EUR|GBP|CAD|AUD|INR|JPY)\b|\bRs\b\.?", flags=re.IGNORECASE
)
_INDIAN_GROUPING_RE = re.compile(r"-?\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d{1,2})?")
_CURRENCY_SYMBOL_RE = re.compile(r"[$€£¥₹]")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(slots=True)
class DateMatch:
    text: str
    value: str
    start: int
    end: int


@dataclass(slots=True)
class MoneyMatch:
    text: str
    amount: float
    start: int
    end: int
    score: float


def collapse_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value or "").strip()


def _clean_date_text(value: str) -> str:
    cleaned = collapse_whitespace(value)
    cleaned = _ORDINAL_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("Sept ", "Sep ")
    return cleaned


_MDY_FORMATS = (
    "%m/%d/%Y",
    "%m-%d-%Y",
    "%m.%d.%Y",
    "%m/%d/%y",
    "%m-%d-%y",
    "%m.%d.%y",
)
_DMY_FORMATS = (
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d/%m/%y",
    "%d-%m-%y",
    "%d.%m.%y",
)


def _preferred_date_order() -> str:
    """Return ``"DMY"`` or ``"MDY"`` from settings (default ``"DMY"``)."""

    try:  # Imported lazily so this module stays usable without app config.
        from app.config import get_settings

        order = str(get_settings().date_order).upper()
    except (ImportError, ValueError):  # pragma: no cover - defensive
        order = "DMY"
    return order if order in {"DMY", "MDY"} else "DMY"


def parse_date_value(value: str, *, order: str | None = None) -> date | None:
    """Parse a free-form date string.

    Unambiguous dates (``13/12/2022``, ``2022-12-03``, ``3 Dec 2022``) parse
    the same way everywhere. Ambiguous numeric dates such as ``03/12/22`` use
    ``order`` (``"DMY"`` or ``"MDY"``), defaulting to the ``DATE_ORDER``
    setting.
    """

    raw = _clean_date_text(value)
    if not raw:
        return None
    # Strip surrounding prose while retaining the first date-looking token.
    match = DATE_RE.search(raw)
    candidate = match.group(0) if match else raw
    candidate = candidate.replace(",", " ")
    candidate = collapse_whitespace(candidate)
    candidate = candidate.rstrip(".")
    if not candidate:
        return None

    resolved_order = (order or _preferred_date_order()).upper()
    numeric = (
        _MDY_FORMATS + _DMY_FORMATS
        if resolved_order == "MDY"
        else _DMY_FORMATS + _MDY_FORMATS
    )
    formats = (
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%Y.%m.%d",
        *numeric,
        "%b %d %Y",
        "%B %d %Y",
        "%d %b %Y",
        "%d %B %Y",
        "%d-%b-%Y",
        "%d-%b-%y",
        "%b-%d-%Y",
        "%B-%d-%Y",
        "%Y%m%d",
    )
    for fmt in formats:
        try:
            parsed = datetime.strptime(
                candidate.title() if "%b" in fmt or "%B" in fmt else candidate, fmt
            )
        except ValueError:
            continue
        if 1900 <= parsed.year <= 2100:
            return parsed.date()
    return None


def normalise_date(value: str, *, order: str | None = None) -> str | None:
    """Return an ISO-8601 date (YYYY-MM-DD) or ``None`` when unparseable."""

    parsed = parse_date_value(value, order=order)
    return parsed.isoformat() if parsed else None


def find_date(text: str) -> DateMatch | None:
    match = DATE_RE.search(text or "")
    if not match:
        return None
    iso = normalise_date(match.group(0))
    if iso is None:
        return None
    return DateMatch(
        text=match.group(0).strip(), value=iso, start=match.start(), end=match.end()
    )


def parse_amount(value: str | float | None) -> float | None:
    """Parse a monetary string such as ``$1,234.50`` or ``(45.00)``.

    Supports US/UK grouping (``1,234.56``) and decimal-comma values
    (``1234,56``) while rejecting percentages and malformed text.
    """

    if value is None:
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        return round(numeric, 2) if math.isfinite(numeric) else None
    raw = collapse_whitespace(str(value))
    if not raw or "%" in raw:
        return None

    negative = raw.startswith("(") and raw.endswith(")")
    if negative:
        raw = raw[1:-1].strip()
    raw = _CURRENCY_CODE_RE.sub("", raw)
    raw = _CURRENCY_SYMBOL_RE.sub("", raw)
    raw = raw.replace(" ", "")
    if not raw or raw in {"-", ".", "-."}:
        return None

    if _INDIAN_GROUPING_RE.fullmatch(raw):
        raw = raw.replace(",", "")
    if "," in raw:
        if "." in raw:
            if raw.rfind(",") > raw.rfind("."):
                if not re.fullmatch(r"-?\d{1,3}(?:\.\d{3})*,\d{1,2}", raw):
                    return None
                raw = raw.replace(".", "").replace(",", ".")
            else:
                if not re.fullmatch(r"-?\d{1,3}(?:,\d{3})*\.\d{1,2}", raw):
                    return None
                raw = raw.replace(",", "")
        elif re.fullmatch(r"-?\d{1,3}(?:,\d{3})+", raw):
            raw = raw.replace(",", "")
        elif re.fullmatch(r"-?\d+,\d{1,2}", raw):
            raw = raw.replace(",", ".")
        else:
            return None
    if re.search(r"[^0-9.\-]", raw):
        return None

    try:
        amount = float(raw)
    except ValueError:
        return None
    if not math.isfinite(amount):
        return None
    if negative:
        amount = -abs(amount)
    return round(amount, 2)


def _money_score(token: str) -> float:
    score = 0.0
    if any(symbol in token for symbol in "$€£¥₹"):
        score += 4.0
    if re.search(r"(?:USD|EUR|GBP|CAD|AUD|INR|JPY|\bRs\b)", token, flags=re.IGNORECASE):
        score += 3.0
    if "." in token:
        score += 2.0
    if "," in token:
        score += 1.5
    digits = re.sub(r"\D", "", token)
    if len(digits) >= 5:
        score += 0.5
    return score


def find_money_matches(text: str, *, skip_years: bool = True) -> list[MoneyMatch]:
    matches: list[MoneyMatch] = []
    for match in MONEY_RE.finditer(text or ""):
        token = match.group(0).strip()
        # Skip percentage rates such as "VAT 20%" or "GST 18 %". Only the
        # characters *after* the number matter: in "VAT 20% 200.00" the amount
        # 200.00 follows a percent sign and is a genuine monetary value.
        after = text[match.end() : match.end() + 2]
        if after.lstrip().startswith("%"):
            continue
        amount = parse_amount(token)
        if amount is None:
            continue
        digits = re.sub(r"\D", "", token)
        score = _money_score(token)
        if (
            skip_years
            and len(digits) == 4
            and digits.startswith(("19", "20"))
            and not any(symbol in token for symbol in "$€£¥₹")
            and "." not in token
            and "," not in token
        ):
            continue
        matches.append(
            MoneyMatch(
                text=token,
                amount=amount,
                start=match.start(),
                end=match.end(),
                score=score,
            )
        )
    return matches


def find_money(
    text: str,
    *,
    prefer: str = "last",
    minimum_score: float = 0.0,
) -> MoneyMatch | None:
    matches = [
        match for match in find_money_matches(text) if match.score >= minimum_score
    ]
    if not matches:
        return None
    if prefer == "first":
        return matches[0]
    if prefer == "strongest":
        return max(matches, key=lambda match: (match.score, match.start))
    return matches[-1]


def clean_value(value: str, *, max_length: int = 200) -> str:
    """Normalise OCR-spaced text into a compact field value."""

    cleaned = collapse_whitespace(value)
    cleaned = cleaned.strip(" \t\r\n:;,.|-–—_")
    # Repair spacing before punctuation introduced by word-level joining.
    cleaned = re.sub(r"\s+([,.;:!?%])", r"\1", cleaned)
    cleaned = re.sub(r"([(])\s+", r"\1", cleaned)
    return cleaned[:max_length].strip()
