"""Business-rule and routing tests for the validator."""

from __future__ import annotations

from app.enums import DocumentStatus, DocumentType
from app.pipeline.validator import validate_document


def _field(value: str, confidence: float = 0.95) -> dict[str, object]:
    return {"value": value, "confidence": confidence}


def _valid_invoice() -> dict[str, dict[str, object]]:
    return {
        "invoice_number": _field("INV-2026-0042"),
        "vendor_name": _field("ACME Office Supplies"),
        "customer_name": _field("Northwind Traders"),
        "date": _field("2026-05-14"),
        "subtotal": _field("$1,120.00"),
        "tax_amount": _field("$112.00"),
        "total_amount": _field("$1,232.00"),
    }


def test_valid_invoice_is_verified() -> None:
    result = validate_document(DocumentType.INVOICE, _valid_invoice())

    assert result.status is DocumentStatus.VERIFIED
    assert result.is_valid is True
    assert result.errors == []
    assert result.warnings == []
    assert any(rule.rule == "math_consistency" and rule.passed for rule in result.rules)


def test_math_mismatch_requires_review() -> None:
    fields = _valid_invoice()
    fields["total_amount"] = _field("$1,252.00")

    result = validate_document(DocumentType.INVOICE, fields)

    assert result.status is DocumentStatus.NEEDS_REVIEW
    assert any("inconsistent" in error for error in result.errors)


def test_math_within_tolerance_is_verified() -> None:
    fields = _valid_invoice()
    fields["total_amount"] = _field("$1,232.50")

    result = validate_document(DocumentType.INVOICE, fields)

    assert result.status is DocumentStatus.VERIFIED


def test_missing_mandatory_field_requires_review() -> None:
    fields = _valid_invoice()
    del fields["invoice_number"]

    result = validate_document(DocumentType.INVOICE, fields)

    assert result.status is DocumentStatus.NEEDS_REVIEW
    assert any("invoice_number" in error for error in result.errors)


def test_low_confidence_field_requires_review() -> None:
    fields = _valid_invoice()
    fields["tax_amount"] = _field("$112.00", confidence=0.60)

    result = validate_document(DocumentType.INVOICE, fields)

    assert result.status is DocumentStatus.NEEDS_REVIEW
    assert any(
        "tax_amount" in error and "confidence" in error for error in result.errors
    )


def test_invalid_date_requires_review() -> None:
    fields = _valid_invoice()
    fields["date"] = _field("not-a-date")

    result = validate_document(DocumentType.INVOICE, fields)

    assert result.status is DocumentStatus.NEEDS_REVIEW
    assert any("not a recognised date" in error for error in result.errors)


def test_missing_money_fields_warn_but_do_not_block() -> None:
    fields = {
        "vendor_name": _field("Corner Cafe"),
        "date": _field("2026-06-01"),
        "total_amount": _field("$18.50"),
    }

    result = validate_document(DocumentType.RECEIPT, fields)

    assert result.status is DocumentStatus.VERIFIED
    assert any("could not be verified" in warning for warning in result.warnings)


def test_low_classification_confidence_blocks_auto_verification() -> None:
    from app.enums import DocumentStatus, DocumentType
    from app.pipeline.validator import validate_document

    fields = {
        "customer_name": {"value": "Jane Doe", "confidence": 0.99},
        "date": {"value": "2026-05-14", "confidence": 0.99},
        "id_number": {"value": "A1234567", "confidence": 0.99},
    }
    uncertain = validate_document(
        DocumentType.IDENTITY_DOC, fields, classification_confidence=0.4
    )
    confirmed = validate_document(
        DocumentType.IDENTITY_DOC, fields, classification_confidence=1.0
    )
    assert uncertain.status is DocumentStatus.NEEDS_REVIEW
    assert any("document type" in error for error in uncertain.errors)
    assert confirmed.status is DocumentStatus.VERIFIED
