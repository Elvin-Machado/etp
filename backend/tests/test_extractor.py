"""Extractor schema-coverage tests."""

from __future__ import annotations

from itertools import pairwise

from app.enums import SCHEMA_FIELDS_BY_TYPE, DocumentType, FieldSource
from app.pipeline.extractor import (
    ExtractedField,
    ensure_schema_fields,
    extract_heuristic,
)
from app.pipeline.ocr_engine import DocumentOCR, OCRResult


def _empty_ocr() -> DocumentOCR:
    return DocumentOCR(pages=[OCRResult(page=1, width=1000, height=1000)])


def test_heuristic_emits_empty_placeholders_for_every_schema_field() -> None:
    ocr = _empty_ocr()

    for document_type, schema_fields in SCHEMA_FIELDS_BY_TYPE.items():
        result = extract_heuristic(ocr, document_type)

        assert tuple(result.fields) == schema_fields
        assert all(field.value == "" for field in result.fields.values())
        assert all(field.confidence == 0.0 for field in result.fields.values())
        assert all(
            field.source is FieldSource.SCHEMA for field in result.fields.values()
        )


def test_ensure_schema_fields_keeps_detected_and_extra_fields() -> None:
    detected = ExtractedField(
        field_name="invoice_number",
        value="INV-2026-0042",
        confidence=0.95,
        bbox=[1, 2, 3, 4],
        page=2,
        source=FieldSource.HEURISTIC,
    )
    extra = ExtractedField(
        field_name="purchase_order",
        value="PO-9",
        confidence=0.70,
        bbox=None,
        page=1,
        source=FieldSource.LAYOUTLM,
    )

    ordered = ensure_schema_fields(
        {"invoice_number": detected, "purchase_order": extra},
        DocumentType.INVOICE,
    )

    assert tuple(ordered) == (
        *SCHEMA_FIELDS_BY_TYPE[DocumentType.INVOICE],
        "purchase_order",
    )
    assert ordered["invoice_number"] is detected
    assert ordered["purchase_order"] is extra
    assert ordered["vendor_name"].value == ""
    assert ordered["vendor_name"].source is FieldSource.SCHEMA


# --- Helpers for synthetic OCR ---------------------------------------------


def _line(text: str, y0: int, y1: int, *, x0: int = 50, conf: float = 0.95):
    from app.pipeline.ocr_engine import OCRLine, OCRWord

    words = []
    x = x0
    for index, token in enumerate(text.split()):
        width = 12 * len(token)
        box = [x, y0, x + width, y1]
        words.append(
            OCRWord(
                text=token,
                confidence=conf,
                bbox=box,
                normalized_bbox=box,
                page=1,
                block_num=1,
                paragraph_num=1,
                line_num=y0,
                word_num=index,
            )
        )
        x += width + 10
    bbox = [x0, y0, x, y1]
    return OCRLine(text=text, words=words, bbox=bbox, normalized_bbox=bbox, page=1)


def _ocr(lines) -> DocumentOCR:
    page = OCRResult(page=1, width=1000, height=1000)
    page.lines = list(lines)
    page.words = [word for line in lines for word in line.words]
    page.text = "\n".join(line.text for line in lines)
    return DocumentOCR(pages=[page])


def _field(
    name: str, value: str, confidence: float, source: FieldSource
) -> ExtractedField:
    return ExtractedField(
        field_name=name,
        value=value,
        confidence=confidence,
        bbox=None,
        page=1,
        source=source,
    )


# --- Camera overlays and letterheads ----------------------------------------


def test_camera_timestamp_overlay_is_not_used_as_document_date() -> None:
    ocr = _ocr(
        [
            _line("Electrical Accessories", 80, 110),
            _line("Description Qty Rate Amount", 300, 320),
            _line("Thiruvail Karnataka Dec 4, 2026, 15:28", 950, 975),
        ]
    )
    result = extract_heuristic(ocr, DocumentType.RECEIPT)
    assert result.fields["date"].value == ""


def test_labelled_date_is_still_found_next_to_an_overlay() -> None:
    ocr = _ocr(
        [
            _line("Corner Cafe", 60, 100),
            _line("Date: 03/12/2022", 200, 220),
            _line("Thiruvail Karnataka Dec 4, 2026, 15:28", 950, 975),
        ]
    )
    result = extract_heuristic(ocr, DocumentType.RECEIPT)
    assert result.fields["date"].value == "2022-12-03"


def test_large_letterhead_vendor_can_pass_threshold_but_plain_line_cannot() -> None:
    body = [_line(f"Item {n} 10.00", 400 + n * 30, 420 + n * 30) for n in range(6)]
    big = extract_heuristic(
        _ocr([_line("ACME SUPPLIES", 40, 100), *body]), DocumentType.RECEIPT
    )
    plain = extract_heuristic(
        _ocr([_line("ACME SUPPLIES", 40, 60), *body]), DocumentType.RECEIPT
    )
    assert big.fields["vendor_name"].value == "ACME SUPPLIES"
    assert big.fields["vendor_name"].confidence >= 0.85
    assert plain.fields["vendor_name"].confidence < 0.85


def test_tax_after_percentage_rate_is_extracted() -> None:
    ocr = _ocr(
        [
            _line("ACME", 40, 100),
            _line("Subtotal 1,000.00", 500, 520),
            _line("VAT 20% 200.00", 540, 560),
            _line("Total 1,200.00", 580, 600),
        ]
    )
    result = extract_heuristic(ocr, DocumentType.RECEIPT)
    assert result.fields["tax_amount"].value == "200.00"


# --- Model / heuristic merge ---------------------------------------------------


def test_merge_keeps_fields_found_by_only_one_source() -> None:
    from app.pipeline.extractor import merge_extractions

    merged, _ = merge_extractions(
        {"total_amount": _field("total_amount", "1,200.00", 0.9, FieldSource.LAYOUTLM)},
        {
            "invoice_number": _field(
                "invoice_number", "INV-1", 0.88, FieldSource.HEURISTIC
            )
        },
    )
    assert merged["total_amount"].source is FieldSource.LAYOUTLM
    assert merged["invoice_number"].value == "INV-1"
    assert merged["invoice_number"].source is FieldSource.HEURISTIC


def test_merge_agreement_boosts_confidence() -> None:
    from app.pipeline.extractor import merge_extractions

    merged, notes = merge_extractions(
        {
            "total_amount": _field(
                "total_amount", "₹1,200.00", 0.8, FieldSource.LAYOUTLM
            )
        },
        {"total_amount": _field("total_amount", "1200", 0.8, FieldSource.HEURISTIC)},
    )
    field = merged["total_amount"]
    assert field.source is FieldSource.ENSEMBLE
    assert field.confidence > 0.8
    assert any("agree" in note for note in notes)


def test_merge_disagreement_is_penalised() -> None:
    from app.pipeline.extractor import DISAGREEMENT_PENALTY, merge_extractions

    merged, notes = merge_extractions(
        {
            "total_amount": _field(
                "total_amount", "1,200.00", 0.95, FieldSource.LAYOUTLM
            )
        },
        {"total_amount": _field("total_amount", "200.00", 0.9, FieldSource.HEURISTIC)},
    )
    field = merged["total_amount"]
    assert field.value == "1,200.00"
    assert field.confidence == round(0.95 * DISAGREEMENT_PENALTY, 4)
    assert field.confidence < 0.85
    assert any("disagreement" in note for note in notes)


def test_word_windows_cover_every_word_with_overlap() -> None:
    from app.pipeline.extractor import DocumentExtractor

    extractor = DocumentExtractor()
    assert extractor._word_windows(50) == [(0, 50)]
    windows = extractor._word_windows(520)
    covered = set()
    for start, end in windows:
        covered.update(range(start, end))
    assert covered == set(range(520))
    assert all(b[0] < a[1] for a, b in pairwise(windows))
