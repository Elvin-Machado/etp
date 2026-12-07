"""Document classifier tests (keywords and model ensemble)."""

from __future__ import annotations

from app.enums import DocumentType
from app.pipeline.classifier import classify_keywords, ensemble


def test_keywords_classify_an_invoice() -> None:
    result = classify_keywords(
        "TAX INVOICE Invoice No: 42 Bill To: Jane Subtotal 10.00"
    )
    assert result.document_type is DocumentType.INVOICE
    assert result.confidence > 0.85
    assert result.method == "keywords"


def test_no_cues_yields_low_confidence_fallback() -> None:
    result = classify_keywords("zz qq")
    assert result.confidence <= 0.2


def test_ensemble_agreement_keeps_high_confidence() -> None:
    keyword = classify_keywords(
        "TAX INVOICE Invoice No: 42 Bill To: Jane Subtotal 10.00"
    )
    result = ensemble(
        keyword,
        {
            "INVOICE": 0.97,
            "RECEIPT": 0.01,
            "APPLICATION_FORM": 0.01,
            "IDENTITY_DOC": 0.01,
        },
    )
    assert result.document_type is DocumentType.INVOICE
    assert result.confidence >= 0.85
    assert result.method == "layoutlmv3+keywords"


def test_ensemble_disagreement_routes_to_review() -> None:
    keyword = classify_keywords(
        "TAX INVOICE Invoice No: 42 Bill To: Jane Subtotal 10.00"
    )
    result = ensemble(
        keyword,
        {
            "INVOICE": 0.02,
            "RECEIPT": 0.95,
            "APPLICATION_FORM": 0.02,
            "IDENTITY_DOC": 0.01,
        },
    )
    assert result.confidence < 0.85


def test_model_alone_used_when_no_keywords_match() -> None:
    keyword = classify_keywords("zz qq")
    result = ensemble(
        keyword,
        {
            "INVOICE": 0.05,
            "RECEIPT": 0.9,
            "APPLICATION_FORM": 0.03,
            "IDENTITY_DOC": 0.02,
        },
    )
    assert result.document_type is DocumentType.RECEIPT
    assert result.method == "layoutlmv3"
