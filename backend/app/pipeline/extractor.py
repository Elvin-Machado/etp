"""Structured field extraction with LayoutLMv3 and a heuristic fallback.

When a fine-tuned checkpoint is available at ``MODEL_CHECKPOINT_PATH`` the
extractor runs LayoutLMv3 token classification over the RGB page image, OCR
words, and normalised boxes. If weights or ML dependencies are unavailable, the
deterministic label/regex mapper keeps the pipeline fully operational.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean

from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import Settings, get_settings
from app.enums import (
    EXTRACTABLE_FIELDS,
    SCHEMA_FIELDS_BY_TYPE,
    DocumentType,
    FieldSource,
)
from app.pipeline.ocr_engine import DocumentOCR, OCRLine, OCRWord
from app.pipeline.parsing import (
    DATE_RE,
    MONEY_RE,
    MoneyMatch,
    clean_value,
    collapse_whitespace,
    find_date,
    find_money,
    normalise_date,
    parse_amount,
)

logger = logging.getLogger(__name__)

#: Backwards-compatible alias for the canonical per-type schema fields.
FIELDS_BY_TYPE: dict[DocumentType, tuple[str, ...]] = SCHEMA_FIELDS_BY_TYPE

_PUNCTUATION = {",", ".", ";", ":", ")", "]", "%", "!"}
_OPENERS = {"(", "["}
_CURRENCY_SYMBOLS = {"$", "€", "£", "¥", "₹"}

_INVOICE_NUMBER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:invoice|inv)\s*(?:#|no\.?|number|num)\b", re.IGNORECASE),
    re.compile(r"\b(?:invoice|inv)\s*[:#]\s*", re.IGNORECASE),
    re.compile(r"\b(?:document|doc)\s*(?:#|no\.?|number|num)\b", re.IGNORECASE),
    re.compile(r"\b(?:reference|ref)\s*(?:#|no\.?|number|num)\b", re.IGNORECASE),
)
_INVOICE_NUMBER_FALLBACK = re.compile(
    r"\b(?:INV|INVOICE)[-_/ ]?\d[\w./-]{2,}\b", re.IGNORECASE
)

_VENDOR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:vendor|seller|supplier|merchant|biller)\s*(?:name)?\b",
        re.IGNORECASE,
    ),
    re.compile(r"^\s*from\s*(?:name)?\b", re.IGNORECASE),
    re.compile(r"^\s*company\s*(?:name)?\b", re.IGNORECASE),
    re.compile(r"^\s*(?:sold|issued)\s+by\b", re.IGNORECASE),
)

_CUSTOMER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:bill|billed|sold|ship|shipped)\s+to\b", re.IGNORECASE),
    re.compile(r"\bcustomer\s*(?:name)?\b", re.IGNORECASE),
    re.compile(r"\bclient\s*(?:name)?\b", re.IGNORECASE),
)
_APPLICANT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:applicant|candidate)(?:'s)?\s*(?:full\s+)?name\b", re.IGNORECASE),
    re.compile(r"^\s*full\s+name\b", re.IGNORECASE),
    re.compile(r"^\s*name\b", re.IGNORECASE),
)
_ID_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*(?:full\s+)?name\b", re.IGNORECASE),
    re.compile(r"\bgiven\s+names?\b", re.IGNORECASE),
    re.compile(r"\bforenames?\b", re.IGNORECASE),
)
_SURNAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsurname\b", re.IGNORECASE),
    re.compile(r"\bfamily\s+name\b", re.IGNORECASE),
    re.compile(r"\blast\s+name\b", re.IGNORECASE),
)
_GIVEN_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bgiven\s+names?\b", re.IGNORECASE),
    re.compile(r"\bforenames?\b", re.IGNORECASE),
    re.compile(r"\bfirst\s+name\b", re.IGNORECASE),
)

_ID_NUMBER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bpassport\s*(?:#|no\.?|number|num)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:national\s+id|identity\s+card|identity|id)\s*(?:#|no\.?|number|num)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:driver'?s|driving)\s+licen[cs]e\s*(?:#|no\.?|number|num)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:application|registration|employee|personal)\s*(?:id|#|no\.?|number)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bdocument\s*(?:#|no\.?|number|num)\b", re.IGNORECASE),
    re.compile(r"\bpersonal\s+(?:no|number)\b", re.IGNORECASE),
)
_ID_NUMBER_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/#-]{2,40}")
_ID_NUMBER_FALLBACK_RE = re.compile(
    r"\b(?:[A-Z]{1,3}[-/]?)?\d{7,12}[A-Z]?\b", re.IGNORECASE
)

_SUBTOTAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsub[\s-]*total\b", re.IGNORECASE),
    re.compile(r"\bnet\s+(?:amount|total)\b", re.IGNORECASE),
    re.compile(r"\bamount\s+before\s+tax\b", re.IGNORECASE),
)
_TAX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:sales\s+tax|vat|gst|hst|service\s+tax|tax\s+amount|tax)\b",
        re.IGNORECASE,
    ),
)
_TOTAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bgrand\s+total\b", re.IGNORECASE),
    re.compile(r"\btotal\s+amount\b", re.IGNORECASE),
    re.compile(r"\bamount\s+due\b", re.IGNORECASE),
    re.compile(r"\bbalance\s+due\b", re.IGNORECASE),
    re.compile(r"\btotal\s+due\b", re.IGNORECASE),
    re.compile(r"\btotal\b", re.IGNORECASE),
)

_VENDOR_SKIP_RE = re.compile(
    r"\b(?:invoice|receipt|statement|tax\s+invoice|bill\s+to|ship\s+to|"
    r"customer|page|original|copy|duplicate|tel|phone|fax|email|www|http)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ExtractedField:
    field_name: str
    value: str
    confidence: float
    bbox: list[int] | None
    page: int
    source: FieldSource
    #: Confidence of the least-readable OCR word in the value. A field can
    #: never be trusted more than its weakest word, whatever the extractor.
    ocr_floor: float | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "field_name": self.field_name,
            "value": self.value,
            "confidence": self.confidence,
            "bbox": self.bbox,
            "page": self.page,
            "source": self.source.value,
        }


@dataclass(slots=True)
class ExtractionResult:
    fields: dict[str, ExtractedField] = field(default_factory=dict)
    raw_text: str = ""
    model_used: bool = False
    model_name: str | None = None
    notes: list[str] = field(default_factory=list)


def ensure_schema_fields(
    fields: Mapping[str, ExtractedField],
    document_type: DocumentType,
) -> dict[str, ExtractedField]:
    """Return fields in schema order, adding empty placeholders when missing.

    Human review needs a text input for every field in the classified
    document's schema, including fields that OCR or the model did not detect.
    Placeholder entries deliberately have an empty value and zero confidence so
    validation still routes the document to review; they do not become part of
    a verified document unless a reviewer supplies a value.
    """

    ordered: dict[str, ExtractedField] = {}
    for field_name in SCHEMA_FIELDS_BY_TYPE.get(document_type, ()):
        ordered[field_name] = fields.get(field_name) or ExtractedField(
            field_name=field_name,
            value="",
            confidence=0.0,
            bbox=None,
            page=1,
            source=FieldSource.SCHEMA,
        )

    # Retain model/heuristic fields that are not part of the standard schema.
    for field_name, extracted in fields.items():
        if field_name not in ordered:
            ordered[field_name] = extracted
    return ordered


_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
#: Normalised (0-1000) vertical bands where phone cameras burn in overlays.
_OVERLAY_TOP_BAND = 60
_OVERLAY_BOTTOM_BAND = 920


def is_camera_overlay(line: OCRLine) -> bool:
    """Return True for burned-in camera stamps such as
    ``"Thiruvail Karnataka Dec 4, 2026, 15:28"``.

    Phone gallery/GPS camera apps print the capture time along the very top or
    bottom edge of the photo. Those dates are not document dates, so the
    heuristic extractor ignores lines in the outer bands that carry a clock
    time.
    """

    y0, y1 = line.normalized_bbox[1], line.normalized_bbox[3]
    in_band = y0 >= _OVERLAY_BOTTOM_BAND or y1 <= _OVERLAY_TOP_BAND
    return in_band and bool(_TIME_RE.search(line.text))


#: How far a field's confidence may exceed its weakest OCR word.
OCR_FLOOR_MARGIN = 0.04
#: Confidence cap for an amount whose decimals OCR visibly dropped.
TRUNCATED_AMOUNT_CONFIDENCE = 0.6


def _norm_token(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", text.lower())


def value_word_floor(words: Sequence[OCRWord], value: str) -> float | None:
    """Minimum OCR confidence of the words that make up ``value``."""

    target = _norm_token(value)
    if not target:
        return None
    confidences = [
        word.confidence
        for word in words
        if (token := _norm_token(word.text)) and token in target
    ]
    return min(confidences) if confidences else None


def apply_ocr_floor(confidence: float, floor: float | None) -> float:
    if floor is None:
        return confidence
    return round(min(confidence, floor + OCR_FLOOR_MARGIN), 4)


def amount_looks_truncated(context: str, amount_text: str) -> bool:
    """True when OCR read e.g. ``2,384.`` (decimal separator, digits lost)."""

    pattern = re.escape(amount_text.strip()) + r"[.,](?!\d)"
    return bool(re.search(pattern, context))


@dataclass(slots=True)
class _LabelHit:
    value: str
    line: OCRLine
    factor: float


def _join_words(words: Sequence[str]) -> str:
    """Join word-level tokens without introducing spaces before punctuation."""

    output = ""
    previous = ""
    for token in words:
        token = token.strip()
        if not token:
            continue
        if not output:
            output = token
        elif (
            token in _PUNCTUATION
            or previous in _OPENERS
            or previous.endswith(("-", "/", "(", "["))
            or previous in _CURRENCY_SYMBOLS
        ):
            output += token
        else:
            output += f" {token}"
        previous = token
    return output.strip()


def _average_confidence(words: Sequence[OCRWord]) -> float:
    if not words:
        return 0.0
    return round(mean(word.confidence for word in words), 4)


def _line_confidence(line: OCRLine) -> float:
    return line.confidence


def _strip_leading_label(text: str) -> str:
    """Remove a short known label from the start of a continuation line."""

    value = collapse_whitespace(text)
    match = re.match(
        r"^(?:full\s+name|customer(?:\s+name)?|client(?:\s+name)?|"
        r"applicant(?:\s+name)?|name|company(?:\s+name)?|vendor|"
        r"address|attention|attn|to)\s*[:#-]\s*(.+)$",
        value,
        flags=re.IGNORECASE,
    )
    return match.group(1).strip() if match else value


def _clean_name(value: str) -> str:
    cleaned = clean_value(value, max_length=160)
    cleaned = re.split(
        r"\s+(?:invoice|receipt)\s*(?:#|no\.?|number)\b",
        cleaned,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    cleaned = re.sub(
        r"\s+(?:date|due\s+date|invoice\s+date|total|customer\s+id|name|"
        r"address|phone(?:\s+no\.?)?|email|gstin|ship\s+to|bill\s+to)\s*[:#].*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = DATE_RE.sub("", cleaned)
    return clean_value(cleaned, max_length=160)


def _valid_name(value: str) -> bool:
    cleaned = _clean_name(value)
    if len(cleaned) < 2 or len(cleaned) > 160:
        return False
    if not re.search(r"[A-Za-z]{2}", cleaned):
        return False
    lowered = cleaned.lower()
    if lowered in {
        "invoice",
        "receipt",
        "date",
        "total",
        "customer",
        "vendor",
        "bill to",
        "ship to",
        "name",
    }:
        return False
    if MONEY_RE.fullmatch(cleaned):
        return False
    return True


def _find_labeled_value(
    lines: Sequence[OCRLine],
    patterns: Sequence[re.Pattern[str]],
    *,
    cleaner: Callable[[str], str] = _clean_name,
    validator: Callable[[str], bool] = _valid_name,
    factor: float = 0.95,
    allow_next_line: bool = True,
    skip_patterns: Sequence[re.Pattern[str]] = (),
) -> _LabelHit | None:
    for pattern in patterns:
        for index, line in enumerate(lines):
            if any(skip.search(line.text) for skip in skip_patterns):
                continue
            match = pattern.search(line.text)
            if not match:
                continue
            remainder = re.sub(r"^[\s:.#\-–—|]+", "", line.text[match.end() :]).strip()
            if remainder:
                value = cleaner(remainder)
                if value and validator(value):
                    return _LabelHit(value=value, line=line, factor=factor)
            if allow_next_line and index + 1 < len(lines):
                next_line = lines[index + 1]
                if any(skip.search(next_line.text) for skip in skip_patterns):
                    continue
                candidate = _strip_leading_label(next_line.text)
                value = cleaner(candidate)
                if value and validator(value):
                    return _LabelHit(value=value, line=next_line, factor=factor * 0.97)
    return None


def _extract_invoice_number(lines: Sequence[OCRLine]) -> _LabelHit | None:
    def cleaner(value: str) -> str:
        match = _ID_NUMBER_TOKEN_RE.search(value)
        if not match:
            return ""
        token = clean_value(match.group(0), max_length=64)
        if not any(char.isdigit() for char in token):
            return ""
        if find_date(token):
            return ""
        return token

    def validator(value: str) -> bool:
        lowered = value.lower().strip(".:#-/")
        return len(value) >= 2 and lowered not in {"number", "date", "invoice", "inv"}

    hit = _find_labeled_value(
        lines,
        _INVOICE_NUMBER_PATTERNS,
        cleaner=cleaner,
        validator=validator,
        factor=0.96,
    )
    if hit:
        return hit
    for line in lines:
        match = _INVOICE_NUMBER_FALLBACK.search(line.text)
        if match:
            token = clean_value(match.group(0), max_length=64)
            return _LabelHit(value=token, line=line, factor=0.78)
    return None


def _letterhead_factor(line: OCRLine, lines: Sequence[OCRLine]) -> float:
    """Score how much an unlabelled top line looks like a vendor letterhead.

    A line printed noticeably larger than the page's typical text and located
    in the top third is very likely the issuer's name; an ordinary-sized first
    line is only a guess and stays below the auto-verification threshold.
    """

    page_lines = [item for item in lines if item.page == line.page]
    heights = sorted(
        item.normalized_bbox[3] - item.normalized_bbox[1]
        for item in page_lines
        if item.normalized_bbox[3] > item.normalized_bbox[1]
    )
    if not heights:
        return 0.82
    median_height = heights[len(heights) // 2]
    height = line.normalized_bbox[3] - line.normalized_bbox[1]
    in_header = line.normalized_bbox[1] <= 330
    if in_header and median_height > 0 and height >= 1.3 * median_height:
        return 0.96
    return 0.82


def _extract_vendor(lines: Sequence[OCRLine]) -> _LabelHit | None:
    hit = _find_labeled_value(
        lines,
        _VENDOR_PATTERNS,
        cleaner=_clean_name,
        validator=_valid_name,
        factor=0.95,
    )
    if hit:
        return hit
    for line in lines[:8]:
        text = line.text.strip()
        if not text or len(text) > 120:
            continue
        if _VENDOR_SKIP_RE.search(text):
            # Letterheads often share a baseline with the document title, e.g.
            # "ACME SUPPLIES INVOICE". Remove the title token and keep the name.
            stripped = re.sub(
                r"\b(?:tax\s+)?invoice\b|\breceipt\b", "", text, flags=re.IGNORECASE
            )
            stripped = clean_value(stripped, max_length=120)
            if not stripped or stripped == text:
                continue
            text = stripped
        if not re.search(r"[A-Za-z]{2}", text):
            continue
        if len(re.findall(r"[A-Za-z]{2,}", text)) < 1:
            continue
        if sum(char.isdigit() for char in text) > len(text) * 0.4:
            continue
        value = _clean_name(text)
        if _valid_name(value) and not DATE_RE.fullmatch(value):
            return _LabelHit(
                value=value, line=line, factor=_letterhead_factor(line, lines)
            )
    return None


def _combine_identity_name(
    surname_hit: _LabelHit, given_hit: _LabelHit | None
) -> tuple[str, OCRLine, float]:
    surname = clean_value(surname_hit.value, max_length=100)
    if given_hit is None:
        if "," in surname:
            parts = [part.strip() for part in surname.split(",", maxsplit=1)]
            if len(parts) == 2 and parts[0] and parts[1]:
                surname = f"{parts[1]} {parts[0]}"
        return _clean_name(surname), surname_hit.line, surname_hit.factor * 0.97
    given = clean_value(given_hit.value, max_length=100)
    combined = _clean_name(f"{given} {surname}")
    line = (
        surname_hit.line
        if surname_hit.line.confidence <= given_hit.line.confidence
        else given_hit.line
    )
    factor = min(surname_hit.factor, given_hit.factor) * 0.97
    return combined, line, factor


def _extract_customer(
    lines: Sequence[OCRLine], document_type: DocumentType
) -> _LabelHit | None:
    if document_type == DocumentType.IDENTITY_DOC:
        surname_hit = _find_labeled_value(
            lines,
            _SURNAME_PATTERNS,
            factor=0.96,
            allow_next_line=True,
        )
        given_hit = _find_labeled_value(
            lines,
            _GIVEN_NAME_PATTERNS,
            factor=0.96,
            allow_next_line=True,
        )
        if surname_hit and given_hit:
            value, line, factor = _combine_identity_name(surname_hit, given_hit)
            if _valid_name(value):
                return _LabelHit(value=value, line=line, factor=factor)
        elif surname_hit:
            value, line, factor = _combine_identity_name(surname_hit, None)
            if _valid_name(value):
                return _LabelHit(value=value, line=line, factor=factor)
        elif given_hit:
            value = _clean_name(given_hit.value)
            if _valid_name(value):
                return _LabelHit(
                    value=value, line=given_hit.line, factor=given_hit.factor * 0.97
                )
        full = _find_labeled_value(
            lines,
            _ID_NAME_PATTERNS,
            factor=0.94,
            allow_next_line=True,
        )
        if full:
            if "," in full.value:
                parts = [part.strip() for part in full.value.split(",", maxsplit=1)]
                if len(parts) == 2 and parts[0] and parts[1]:
                    full.value = _clean_name(f"{parts[1]} {parts[0]}")
            return full
        return None

    patterns = (
        _APPLICANT_PATTERNS
        if document_type == DocumentType.APPLICATION_FORM
        else _CUSTOMER_PATTERNS
    )
    return _find_labeled_value(
        lines,
        patterns,
        factor=0.95,
        allow_next_line=True,
    )


def _extract_date(
    lines: Sequence[OCRLine], document_type: DocumentType
) -> _LabelHit | None:
    if document_type == DocumentType.IDENTITY_DOC:
        patterns = (
            re.compile(r"\bdate\s+of\s+birth\b", re.IGNORECASE),
            re.compile(r"\bdob\b", re.IGNORECASE),
            re.compile(r"\bdate\s+of\s+issue\b", re.IGNORECASE),
            re.compile(r"\bissue\s+date\b", re.IGNORECASE),
            re.compile(r"\bexpiry\s+date\b", re.IGNORECASE),
            re.compile(r"\bvalid\s+until\b", re.IGNORECASE),
            re.compile(r"\bdate\b", re.IGNORECASE),
        )
    elif document_type == DocumentType.APPLICATION_FORM:
        patterns = (
            re.compile(r"\bapplication\s+date\b", re.IGNORECASE),
            re.compile(r"\bdate\s+submitted\b", re.IGNORECASE),
            re.compile(r"\bdate\s+of\s+application\b", re.IGNORECASE),
            re.compile(r"\bdated\b", re.IGNORECASE),
            re.compile(r"\bdate\b", re.IGNORECASE),
        )
    else:
        patterns = (
            re.compile(r"\binvoice\s+date\b", re.IGNORECASE),
            re.compile(r"\bdate\s+of\s+issue\b", re.IGNORECASE),
            re.compile(r"\bissue\s+date\b", re.IGNORECASE),
            re.compile(r"\bdated\b", re.IGNORECASE),
            re.compile(r"\bdate\b(?!\s+of\s+birth)", re.IGNORECASE),
        )

    for pattern in patterns:
        for index, line in enumerate(lines):
            match = pattern.search(line.text)
            if not match:
                continue
            remainder = line.text[match.end() :]
            date_match = find_date(remainder) or find_date(line.text)
            if date_match:
                return _LabelHit(value=date_match.value, line=line, factor=0.96)
            if index + 1 < len(lines):
                next_date = find_date(lines[index + 1].text)
                if next_date:
                    return _LabelHit(
                        value=next_date.value,
                        line=lines[index + 1],
                        factor=0.93,
                    )

    for line in lines:
        date_match = find_date(line.text)
        if date_match:
            return _LabelHit(value=date_match.value, line=line, factor=0.80)
    return None


def _extract_id_number(lines: Sequence[OCRLine]) -> _LabelHit | None:
    def cleaner(value: str) -> str:
        match = _ID_NUMBER_TOKEN_RE.search(value)
        token = clean_value(match.group(0) if match else value[:40], max_length=48)
        if not any(char.isdigit() for char in token):
            return ""
        if find_date(token):
            return ""
        return token

    def validator(value: str) -> bool:
        lowered = value.lower().strip(".:#-/")
        return len(value) >= 3 and lowered not in {"number", "date", "id", "no"}

    hit = _find_labeled_value(
        lines,
        _ID_NUMBER_PATTERNS,
        cleaner=cleaner,
        validator=validator,
        factor=0.96,
    )
    if hit:
        return hit

    for line in lines:
        if not re.search(
            r"\b(?:id|passport|licen[cs]e|identity|document|application)\b",
            line.text,
            flags=re.IGNORECASE,
        ):
            continue
        match = _ID_NUMBER_FALLBACK_RE.search(line.text)
        if match:
            token = match.group(0)
            if not find_date(token) and not MONEY_RE.fullmatch(token):
                return _LabelHit(value=token, line=line, factor=0.72)
    return None


def _find_money_near_line(
    lines: Sequence[OCRLine],
    anchor: OCRLine,
    *,
    minimum_money_score: float,
) -> tuple[OCRLine, MoneyMatch] | None:
    """Find a monetary value on the same visual row as a label.

    Scanned invoices often place labels and right-aligned amounts in separate
    Tesseract blocks, so reading order alone is unreliable.
    """

    anchor_y = (anchor.bbox[1] + anchor.bbox[3]) / 2.0
    anchor_height = max(1, anchor.bbox[3] - anchor.bbox[1])
    candidates: list[tuple[float, float, OCRLine, MoneyMatch]] = []
    for line in lines:
        if line.page != anchor.page or line is anchor:
            continue
        line_y = (line.bbox[1] + line.bbox[3]) / 2.0
        line_height = max(1, line.bbox[3] - line.bbox[1])
        vertical_distance = abs(line_y - anchor_y)
        tolerance = max(18.0, max(anchor_height, line_height) * 1.25)
        if vertical_distance > tolerance:
            continue
        money = find_money(line.text, minimum_score=minimum_money_score)
        if money is None:
            continue
        horizontal_gap = max(0, line.bbox[0] - anchor.bbox[2])
        candidates.append((vertical_distance, horizontal_gap, line, money))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, _, line, money = candidates[0]
    return line, money


def _extract_amount(
    lines: Sequence[OCRLine],
    patterns: Sequence[re.Pattern[str]],
    *,
    field_name: str,
    minimum_money_score: float = 0.0,
) -> _LabelHit | None:
    for pattern in patterns:
        for line in lines:
            match = pattern.search(line.text)
            if not match:
                continue
            lowered = line.text.lower()
            if field_name == "total_amount":
                if "subtotal" in lowered or "sub total" in lowered:
                    continue
                if re.search(
                    r"\btotal\s+tax\b|\btax\s+total\b", lowered
                ) and not re.search(
                    r"\b(?:grand\s+total|total\s+due|total\s+amount|amount\s+due)\b",
                    lowered,
                ):
                    continue
            remainder = line.text[match.end() :]
            money = find_money(remainder, minimum_score=minimum_money_score)
            if money is None:
                money = find_money(line.text, minimum_score=minimum_money_score)
            if money is not None:
                factor = 0.96
                if amount_looks_truncated(line.text, money.text):
                    factor = TRUNCATED_AMOUNT_CONFIDENCE
                return _LabelHit(value=money.text, line=line, factor=factor)
            nearby = _find_money_near_line(
                lines, line, minimum_money_score=minimum_money_score
            )
            if nearby is not None:
                nearby_line, nearby_money = nearby
                factor = 0.94
                if amount_looks_truncated(nearby_line.text, nearby_money.text):
                    factor = TRUNCATED_AMOUNT_CONFIDENCE
                return _LabelHit(
                    value=nearby_money.text, line=nearby_line, factor=factor
                )
    return None


def extract_heuristic(
    ocr: DocumentOCR,
    document_type: DocumentType,
    *,
    settings: Settings | None = None,
) -> ExtractionResult:
    """Extract fields using labels, regular expressions, and layout heuristics."""

    cfg = settings or get_settings()
    lines = [line for line in ocr.lines if not is_camera_overlay(line)]
    candidates: list[tuple[str, _LabelHit | None]] = []

    if document_type in (DocumentType.INVOICE, DocumentType.RECEIPT):
        candidates.append(("invoice_number", _extract_invoice_number(lines)))
        candidates.append(("vendor_name", _extract_vendor(lines)))
    if document_type == DocumentType.INVOICE:
        candidates.append(("customer_name", _extract_customer(lines, document_type)))
    if document_type in (DocumentType.APPLICATION_FORM, DocumentType.IDENTITY_DOC):
        candidates.append(("customer_name", _extract_customer(lines, document_type)))
        candidates.append(("id_number", _extract_id_number(lines)))

    candidates.append(("date", _extract_date(lines, document_type)))

    if document_type in (DocumentType.INVOICE, DocumentType.RECEIPT):
        candidates.append(
            (
                "subtotal",
                _extract_amount(
                    lines,
                    _SUBTOTAL_PATTERNS,
                    field_name="subtotal",
                    minimum_money_score=0.0,
                ),
            )
        )
        candidates.append(
            (
                "tax_amount",
                _extract_amount(
                    lines,
                    _TAX_PATTERNS,
                    field_name="tax_amount",
                    minimum_money_score=1.0,
                ),
            )
        )
        candidates.append(
            (
                "total_amount",
                _extract_amount(
                    lines,
                    _TOTAL_PATTERNS,
                    field_name="total_amount",
                    minimum_money_score=0.0,
                ),
            )
        )

    fields: dict[str, ExtractedField] = {}
    for field_name, hit in candidates:
        if hit is None or field_name not in EXTRACTABLE_FIELDS:
            continue
        if not hit.value:
            continue
        value = clean_value(hit.value, max_length=200)
        floor = value_word_floor(hit.line.words, value)
        confidence = min(
            cfg.heuristic_confidence_cap,
            max(0.0, round(_line_confidence(hit.line) * hit.factor, 4)),
        )
        fields[field_name] = ExtractedField(
            field_name=field_name,
            value=value,
            confidence=apply_ocr_floor(confidence, floor),
            bbox=list(hit.line.normalized_bbox),
            page=hit.line.page,
            source=FieldSource.HEURISTIC,
            ocr_floor=floor,
        )

    return ExtractionResult(
        fields=ensure_schema_fields(fields, document_type),
        raw_text=ocr.text,
        model_used=False,
        model_name=None,
        notes=["LayoutLMv3 weights unavailable; deterministic heuristics used"],
    )


def _normalise_field_value(field_name: str, value: str) -> str:
    cleaned = clean_value(value, max_length=240)
    if field_name == "date":
        compact = re.sub(r"\s*([/.\-])\s*", r"\1", cleaned)
        return normalise_date(compact) or cleaned
    if field_name in {"subtotal", "tax_amount", "total_amount"}:
        money = find_money(cleaned, prefer="strongest")
        return money.text if money else cleaned
    if field_name in {"vendor_name", "customer_name"}:
        return _clean_name(cleaned)
    if field_name == "invoice_number":
        return (
            cleaned.replace(" ", "")
            if any(char.isdigit() for char in cleaned)
            else cleaned
        )
    return cleaned


class DocumentExtractor:
    """Lazy LayoutLMv3 extractor with heuristic fallback."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._processor = None
        self._model = None
        self._device = "cpu"
        self._id2label: dict[int, str] = {}
        self._load_attempted = False
        self._load_error: str | None = None
        self._model_name: str | None = None
        self._model_lock = threading.Lock()
        self._inference_lock = threading.Lock()
        self._runtime_disabled_reason: str | None = None

    @property
    def model_loaded(self) -> bool:
        return self._model is not None and self._processor is not None

    @property
    def load_error(self) -> str | None:
        return self._load_error or self._runtime_disabled_reason

    @property
    def model_name(self) -> str | None:
        return self._model_name

    def load(self) -> bool:
        """Load the checkpoint now (idempotent); return True when ready."""

        return self._ensure_model()

    def checkpoint_available(self) -> bool:
        path = Path(self.settings.model_checkpoint_path)
        return path.is_dir() and (path / "config.json").is_file()

    def _ensure_model(self) -> bool:
        if self._runtime_disabled_reason:
            return False
        if self.model_loaded:
            return True
        if not self.settings.enable_layoutlm:
            self._load_error = "LayoutLMv3 disabled by configuration"
            return False
        if not self.checkpoint_available():
            self._load_error = (
                f"Checkpoint not found at {self.settings.model_checkpoint_path}"
            )
            return False
        with self._model_lock:
            if self.model_loaded:
                return True
            if self._load_attempted:
                return False
            self._load_attempted = True
            try:
                import torch
                from transformers import (
                    LayoutLMv3ForTokenClassification,
                    LayoutLMv3Processor,
                )
            except ImportError as exc:
                self._load_error = (
                    "torch/transformers are not installed; install the model "
                    f"extras to enable LayoutLMv3 ({exc})"
                )
                logger.warning(self._load_error)
                return False

            checkpoint = str(self.settings.model_checkpoint_path)
            try:
                self._processor = LayoutLMv3Processor.from_pretrained(
                    checkpoint, apply_ocr=False
                )
                self._model = LayoutLMv3ForTokenClassification.from_pretrained(
                    checkpoint
                )
                if self._model is None:
                    raise ValueError("model returned None")
                id2label = {
                    int(index): str(label)
                    for index, label in self._model.config.id2label.items()
                }
                supported = {
                    self._parse_tag(label)[1]
                    for label in id2label.values()
                    if self._parse_tag(label)[1] is not None
                }
                if not supported:
                    raise ValueError("checkpoint labels do not contain IDP BIO fields")
                device = self.settings.layoutlm_device.strip().lower()
                if device == "auto":
                    device = "cuda" if torch.cuda.is_available() else "cpu"
                if device.startswith("cuda") and not torch.cuda.is_available():
                    logger.warning("CUDA requested but unavailable; using CPU")
                    device = "cpu"
                self._device = device
                self._id2label = id2label
                self._model.to(device)
                self._model.eval()
                self._model_name = checkpoint
                logger.info(
                    "Loaded LayoutLMv3 checkpoint %s on %s (fields: %s)",
                    checkpoint,
                    device,
                    ", ".join(sorted(supported)),
                )
                return True
            except Exception as exc:  # pragma: no cover - model-specific
                self._model = None
                self._processor = None
                self._load_error = f"Failed to load LayoutLMv3 checkpoint: {exc}"
                logger.exception(self._load_error)
                return False

    @staticmethod
    def _parse_tag(label: str) -> tuple[str | None, str | None]:
        raw = str(label or "").strip()
        if not raw or raw.upper() in {"O", "LABEL_0"}:
            return None, None
        match = re.match(r"^([BI])[-_](.+)$", raw, flags=re.IGNORECASE)
        if not match:
            return None, None
        prefix = match.group(1).upper()
        field_name = match.group(2).strip().lower().replace(" ", "_").replace("-", "_")
        if field_name not in EXTRACTABLE_FIELDS:
            return None, None
        return prefix, field_name

    def _word_windows(self, count: int) -> list[tuple[int, int]]:
        """Overlapping ``[start, end)`` word windows covering ``count`` words."""

        size = self.settings.layoutlm_window_words
        stride = max(1, min(self.settings.layoutlm_window_stride, size))
        if count <= size:
            return [(0, count)]
        windows: list[tuple[int, int]] = []
        start = 0
        while True:
            end = min(count, start + size)
            windows.append((start, end))
            if end >= count:
                break
            start += stride
        return windows

    def _infer_page(
        self,
        image_path: Path,
        ocr_page,
        *,
        page_number: int,
    ) -> dict[str, ExtractedField]:
        if self._model is None or self._processor is None:
            return {}
        try:
            import torch
        except ImportError:  # pragma: no cover - guarded by _ensure_model
            return {}

        words = ocr_page.words
        if not words:
            return {}

        try:
            with Image.open(image_path) as opened:
                image = ImageOps.exif_transpose(opened).convert("RGB").copy()
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise RuntimeError(f"Cannot open page image for LayoutLMv3: {exc}") from exc

        # Per-word summed label probabilities across (overlapping) windows.
        word_probs: dict[int, torch.Tensor] = {}
        word_hits: dict[int, int] = {}
        try:
            for start, end in self._word_windows(len(words)):
                window = words[start:end]
                encoding = self._processor(
                    images=image,
                    text=[word.text for word in window],
                    boxes=[word.normalized_bbox for word in window],
                    return_tensors="pt",
                    truncation=True,
                    padding="max_length",
                    max_length=self.settings.layoutlm_max_length,
                )
                try:
                    word_ids = encoding.word_ids()
                except (AttributeError, TypeError):
                    word_ids = None
                if word_ids is None:
                    raise RuntimeError("Tokenizer did not expose word_ids")

                inputs = {
                    key: value.to(self._device)
                    for key, value in encoding.items()
                    if hasattr(value, "to")
                }
                with self._inference_lock, torch.no_grad():
                    outputs = self._model(**inputs)
                    probabilities = torch.softmax(outputs.logits, dim=-1)[0].cpu()

                seen: set[int] = set()
                for token_index, word_id in enumerate(word_ids):
                    if word_id is None or word_id in seen:
                        continue
                    seen.add(word_id)  # first sub-token carries the word label
                    global_index = start + int(word_id)
                    if global_index in word_probs:
                        word_probs[global_index] += probabilities[token_index]
                    else:
                        word_probs[global_index] = probabilities[token_index].clone()
                    word_hits[global_index] = word_hits.get(global_index, 0) + 1
        finally:
            image.close()

        predictions: dict[int, tuple[str, str, float]] = {}
        for index, summed in word_probs.items():
            probs = summed / word_hits[index]
            predicted_id = int(torch.argmax(probs).item())
            label = self._id2label.get(predicted_id, "O")
            prefix, field_name = self._parse_tag(label)
            if prefix is None or field_name is None:
                continue
            predictions[index] = (prefix, field_name, float(probs[predicted_id].item()))

        if not predictions:
            return {}

        fields: dict[str, ExtractedField] = {}
        current_field: str | None = None
        span_words: list[OCRWord] = []
        span_scores: list[float] = []
        span_page = page_number

        def flush() -> None:
            nonlocal current_field, span_words, span_scores
            if current_field is None or not span_words:
                current_field = None
                span_words = []
                span_scores = []
                return
            raw_value = _join_words([word.text for word in span_words])
            value = _normalise_field_value(current_field, raw_value)
            if value:
                model_confidence = mean(span_scores) if span_scores else 0.0
                ocr_confidence = _average_confidence(span_words)
                floor = min(word.confidence for word in span_words)
                confidence = min(
                    0.99,
                    max(
                        0.0,
                        round(0.65 * model_confidence + 0.35 * ocr_confidence, 4),
                    ),
                )
                confidence = apply_ocr_floor(confidence, floor)
                if current_field in {
                    "subtotal",
                    "tax_amount",
                    "total_amount",
                } and re.search(r"\d[.,]$", raw_value.strip()):
                    # OCR kept the decimal separator but lost the digits.
                    confidence = min(confidence, TRUNCATED_AMOUNT_CONFIDENCE)
                x0 = min(word.normalized_bbox[0] for word in span_words)
                y0 = min(word.normalized_bbox[1] for word in span_words)
                x1 = max(word.normalized_bbox[2] for word in span_words)
                y1 = max(word.normalized_bbox[3] for word in span_words)
                existing = fields.get(current_field)
                if existing is None or confidence > existing.confidence:
                    fields[current_field] = ExtractedField(
                        field_name=current_field,
                        value=value,
                        confidence=confidence,
                        bbox=[x0, y0, x1, y1],
                        page=span_page,
                        source=FieldSource.LAYOUTLM,
                        ocr_floor=floor,
                    )
            current_field = None
            span_words = []
            span_scores = []

        for index, word in enumerate(words):
            prediction = predictions.get(index)
            if prediction is None:
                flush()
                continue
            prefix, field_name, score = prediction
            if prefix == "B" or field_name != current_field:
                flush()
                current_field = field_name
                span_words = [word]
                span_scores = [score]
                span_page = word.page
            else:
                span_words.append(word)
                span_scores.append(score)
        flush()
        return fields

    def _extract_with_model(
        self,
        ocr: DocumentOCR,
        page_images: Mapping[int, Path],
    ) -> dict[str, ExtractedField]:
        if not self._ensure_model():
            return {}
        all_fields: dict[str, ExtractedField] = {}
        try:
            for page in ocr.pages:
                image_path = page_images.get(page.page)
                if image_path is None:
                    continue
                page_fields = self._infer_page(image_path, page, page_number=page.page)
                for field_name, extracted in page_fields.items():
                    existing = all_fields.get(field_name)
                    if existing is None or extracted.confidence > existing.confidence:
                        all_fields[field_name] = extracted
        except Exception as exc:  # pragma: no cover - model/runtime specific
            self._runtime_disabled_reason = (
                f"LayoutLMv3 inference failed; using heuristics: {exc}"
            )
            logger.exception(self._runtime_disabled_reason)
            return {}
        return all_fields

    def extract(
        self,
        ocr: DocumentOCR,
        page_images: Mapping[int, Path],
        document_type: DocumentType,
    ) -> ExtractionResult:
        """Extract structured fields for a document.

        LayoutLMv3 and the heuristic extractor both run; their outputs are
        merged field by field (see :func:`merge_extractions`). The model never
        silently discards a value that only the heuristics found, and vice
        versa.
        """

        model_fields: dict[str, ExtractedField] = {}
        if self.settings.enable_layoutlm:
            model_fields = self._extract_with_model(ocr, page_images)

        heuristic = extract_heuristic(ocr, document_type, settings=self.settings)
        if not model_fields:
            if self.settings.enable_layoutlm:
                reason = self.load_error or "model produced no fields"
                heuristic.notes = [f"LayoutLMv3 not used: {reason}"]
            return heuristic

        allowed = set(SCHEMA_FIELDS_BY_TYPE.get(document_type, ()))
        model_fields = {
            name: value for name, value in model_fields.items() if name in allowed
        }
        merged, notes = merge_extractions(model_fields, heuristic.fields)
        notes += reconcile_amounts(merged, model_fields, heuristic.fields)
        return ExtractionResult(
            fields=ensure_schema_fields(merged, document_type),
            raw_text=ocr.text,
            model_used=any(
                item.source in (FieldSource.LAYOUTLM, FieldSource.ENSEMBLE)
                for item in merged.values()
            ),
            model_name=self._model_name,
            notes=notes,
        )


def _comparable(field_name: str, value: str) -> str:
    """Canonical form used to decide whether two extractions agree."""

    if field_name in {"subtotal", "tax_amount", "total_amount"}:
        amount = parse_amount(value)
        return f"{amount:.2f}" if amount is not None else value.strip().lower()
    if field_name == "date":
        return normalise_date(value) or value.strip().lower()
    return re.sub(r"[^0-9a-z]", "", value.lower())


def values_agree(field_name: str, first: str, second: str) -> bool:
    """Return True when two values for ``field_name`` mean the same thing."""

    if not first.strip() or not second.strip():
        return False
    return _comparable(field_name, first) == _comparable(field_name, second)


#: Confidence multiplier applied when the model and heuristics disagree.
DISAGREEMENT_PENALTY = 0.85


def _amounts_consistent(subtotal: float, tax: float, total: float) -> bool:
    return abs(subtotal + tax - total) <= 1.0


def reconcile_amounts(
    merged: dict[str, ExtractedField],
    model_fields: Mapping[str, ExtractedField],
    heuristic_fields: Mapping[str, ExtractedField],
) -> list[str]:
    """Use subtotal + tax = total to pick between conflicting amount readings.

    When the merged amounts do not add up but swapping in the other
    extractor's reading for disputed fields makes them consistent, the
    consistent combination is chosen. Arithmetic is independent evidence, so
    the chosen values keep their own confidence (no disagreement penalty).
    Modifies ``merged`` in place and returns explanatory notes.
    """

    names = ("subtotal", "tax_amount", "total_amount")
    options: dict[str, list[ExtractedField]] = {}
    for name in names:
        candidates = [
            item
            for item in (
                merged.get(name),
                model_fields.get(name),
                heuristic_fields.get(name),
            )
            if item is not None
            and item.value.strip()
            and parse_amount(item.value) is not None
        ]
        unique: list[ExtractedField] = []
        for item in candidates:
            if all(not values_agree(name, item.value, other.value) for other in unique):
                unique.append(item)
        if not unique:
            return []
        options[name] = unique

    def amount(item: ExtractedField) -> float:
        return float(parse_amount(item.value) or 0.0)

    current = [options[name][0] for name in names]
    if _amounts_consistent(*(amount(item) for item in current)):
        return []
    best: tuple[float, list[ExtractedField]] | None = None
    for subtotal in options["subtotal"]:
        for tax in options["tax_amount"]:
            for total in options["total_amount"]:
                combo = [subtotal, tax, total]
                if not _amounts_consistent(*(amount(item) for item in combo)):
                    continue
                score = sum(item.confidence for item in combo)
                if best is None or score > best[0]:
                    best = (score, combo)
    if best is None:
        return []
    notes = []
    for name, chosen in zip(names, best[1], strict=True):
        if chosen is not merged.get(name):
            source_conf = next(
                (
                    item.confidence
                    for item in (model_fields.get(name), heuristic_fields.get(name))
                    if item is not None and values_agree(name, item.value, chosen.value)
                ),
                chosen.confidence,
            )
            merged[name] = ExtractedField(
                field_name=name,
                value=chosen.value,
                confidence=apply_ocr_floor(source_conf, chosen.ocr_floor),
                bbox=chosen.bbox,
                page=chosen.page,
                source=chosen.source,
                ocr_floor=chosen.ocr_floor,
            )
            notes.append(f"{name} set to '{chosen.value}' so subtotal + tax = total")
    return notes


def merge_extractions(
    model_fields: Mapping[str, ExtractedField],
    heuristic_fields: Mapping[str, ExtractedField],
) -> tuple[dict[str, ExtractedField], list[str]]:
    """Merge LayoutLMv3 and heuristic fields into one result.

    * Only one source found a value: keep it with its own confidence.
    * Both agree: keep the model's span, mark it ``ENSEMBLE`` and raise the
      confidence (two independent methods reached the same answer).
    * Both disagree: keep the more confident value but apply a penalty, so
      conflicting evidence is usually routed to human review.
    """

    merged: dict[str, ExtractedField] = {}
    agreed: list[str] = []
    conflicts: list[str] = []
    names = list(dict.fromkeys([*model_fields, *heuristic_fields]))
    for name in names:
        model = model_fields.get(name)
        heuristic = heuristic_fields.get(name)
        if model is not None and not model.value.strip():
            model = None
        if heuristic is not None and not heuristic.value.strip():
            heuristic = None
        if model is None and heuristic is None:
            continue
        if model is None or heuristic is None:
            merged[name] = model or heuristic  # type: ignore[assignment]
            continue
        if _comparable(name, model.value) == _comparable(name, heuristic.value):
            high = max(model.confidence, heuristic.confidence)
            low = min(model.confidence, heuristic.confidence)
            boosted = round(min(0.99, high + (1.0 - high) * low * 0.5), 4)
            # Both extractors read the same OCR text, so agreement cannot make
            # a misread word trustworthy: keep the weakest-word ceiling.
            floors = [
                f for f in (model.ocr_floor, heuristic.ocr_floor) if f is not None
            ]
            floor = min(floors) if floors else None
            merged[name] = ExtractedField(
                field_name=name,
                value=model.value,
                confidence=apply_ocr_floor(boosted, floor),
                bbox=model.bbox or heuristic.bbox,
                page=model.page,
                source=FieldSource.ENSEMBLE,
                ocr_floor=floor,
            )
            agreed.append(name)
        else:
            winner = model if model.confidence >= heuristic.confidence else heuristic
            merged[name] = ExtractedField(
                field_name=name,
                value=winner.value,
                confidence=round(winner.confidence * DISAGREEMENT_PENALTY, 4),
                bbox=winner.bbox,
                page=winner.page,
                source=winner.source,
                ocr_floor=winner.ocr_floor,
            )
            conflicts.append(
                f"{name}: model '{model.value}' vs heuristic '{heuristic.value}'"
            )

    notes = ["LayoutLMv3 extraction merged with heuristics"]
    if agreed:
        notes.append("Model and heuristics agree on: " + ", ".join(agreed))
    if conflicts:
        notes.append("Model/heuristic disagreement: " + "; ".join(conflicts))
    return merged, notes


_EXTRACTOR: DocumentExtractor | None = None
_EXTRACTOR_LOCK = threading.Lock()


def get_extractor(settings: Settings | None = None) -> DocumentExtractor:
    """Return the process-wide extractor (lazy model loading)."""

    global _EXTRACTOR
    if _EXTRACTOR is None:
        with _EXTRACTOR_LOCK:
            if _EXTRACTOR is None:
                _EXTRACTOR = DocumentExtractor(settings)
    return _EXTRACTOR


def reset_extractor() -> None:
    """Reset the singleton (used by tests and after deploying new weights)."""

    global _EXTRACTOR
    with _EXTRACTOR_LOCK:
        _EXTRACTOR = None
