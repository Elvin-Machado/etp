"""Deterministic validation and straight-through-processing routing.

Rules cover mandatory fields, date formats, numeric amounts, monetary
consistency, and per-field confidence. Any error routes the document to
``NEEDS_REVIEW``; warnings alone do not block automatic verification.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.config import Settings, get_settings
from app.enums import AMOUNT_FIELDS, DocumentStatus, DocumentType, Severity
from app.pipeline.parsing import parse_amount, parse_date_value

logger = logging.getLogger(__name__)


class FieldLike(Protocol):
    value: str
    confidence: float


MANDATORY_FIELDS: dict[DocumentType, tuple[str, ...]] = {
    DocumentType.INVOICE: ("invoice_number", "vendor_name", "date", "total_amount"),
    DocumentType.RECEIPT: ("vendor_name", "date", "total_amount"),
    DocumentType.APPLICATION_FORM: ("customer_name", "date"),
    DocumentType.IDENTITY_DOC: ("id_number", "customer_name", "date"),
}

MONEY_TOLERANCE = 1.0


@dataclass(slots=True)
class ValidationIssue:
    severity: Severity
    code: str
    message: str
    field: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity.value,
            "code": self.code,
            "field": self.field,
            "message": self.message,
        }


@dataclass(slots=True)
class RuleResult:
    rule: str
    passed: bool
    message: str
    field: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "passed": self.passed,
            "message": self.message,
            "field": self.field,
        }


@dataclass(slots=True)
class ValidationResult:
    status: DocumentStatus
    is_valid: bool
    issues: list[ValidationIssue] = field(default_factory=list)
    rules: list[RuleResult] = field(default_factory=list)
    confidence_threshold: float = 0.85
    validation_duration_ms: int = 0

    @property
    def errors(self) -> list[str]:
        return [
            issue.message for issue in self.issues if issue.severity == Severity.ERROR
        ]

    @property
    def warnings(self) -> list[str]:
        return [
            issue.message for issue in self.issues if issue.severity == Severity.WARNING
        ]


def _coerce_field(raw: Any) -> tuple[str, float]:
    """Accept ORM rows, extraction dataclasses, or plain dictionaries."""

    if isinstance(raw, Mapping):
        value = str(raw.get("value") or "")
        confidence = float(raw.get("confidence") or 0.0)
        return value, confidence
    value = str(getattr(raw, "value", "") or "")
    confidence = float(getattr(raw, "confidence", 0.0) or 0.0)
    return value, confidence


def _add_issue(
    issues: list[ValidationIssue],
    rules: list[RuleResult],
    *,
    severity: Severity,
    code: str,
    message: str,
    field_name: str | None = None,
    rule: str | None = None,
) -> None:
    issues.append(
        ValidationIssue(
            severity=severity,
            code=code,
            message=message,
            field=field_name,
        )
    )
    if rule:
        rules.append(
            RuleResult(
                rule=rule,
                passed=severity != Severity.ERROR,
                message=message,
                field=field_name,
            )
        )


def validate_document(
    document_type: DocumentType,
    fields: Mapping[str, Any],
    *,
    classification_confidence: float | None = None,
    settings: Settings | None = None,
) -> ValidationResult:
    """Apply all business rules and decide whether human review is required."""

    cfg = settings or get_settings()
    started = time.perf_counter()
    threshold = cfg.confidence_threshold
    issues: list[ValidationIssue] = []
    rules: list[RuleResult] = []

    normalised: dict[str, tuple[str, float]] = {}
    for raw_name, raw_field in fields.items():
        name = str(raw_name).strip().lower()
        if not name:
            continue
        value, confidence = _coerce_field(raw_field)
        normalised[name] = (value.strip(), min(1.0, max(0.0, confidence)))

    # --- Mandatory fields -------------------------------------------------
    mandatory = MANDATORY_FIELDS.get(document_type, ())
    for field_name in mandatory:
        value, _ = normalised.get(field_name, ("", 0.0))
        if not value:
            _add_issue(
                issues,
                rules,
                severity=Severity.ERROR,
                code="MISSING_MANDATORY_FIELD",
                message=f"Mandatory field '{field_name}' is missing for {document_type.value}.",
                field_name=field_name,
                rule=f"mandatory:{field_name}",
            )
        else:
            rules.append(
                RuleResult(
                    rule=f"mandatory:{field_name}",
                    passed=True,
                    message=f"Mandatory field '{field_name}' is present.",
                    field=field_name,
                )
            )

    # --- Date formats -----------------------------------------------------
    date_value, _ = normalised.get("date", ("", 0.0))
    if date_value:
        parsed_date = parse_date_value(date_value)
        if parsed_date is None:
            _add_issue(
                issues,
                rules,
                severity=Severity.ERROR,
                code="INVALID_DATE_FORMAT",
                message=(
                    f"Date value '{date_value}' is not a recognised date. "
                    "Use YYYY-MM-DD, DD/MM/YYYY, or a written month date."
                ),
                field_name="date",
                rule="date_format:date",
            )
        else:
            rules.append(
                RuleResult(
                    rule="date_format:date",
                    passed=True,
                    message=f"Date parsed as {parsed_date.isoformat()}.",
                    field="date",
                )
            )

    # --- Numeric amounts --------------------------------------------------
    parsed_amounts: dict[str, float] = {}
    for field_name in AMOUNT_FIELDS:
        value, _ = normalised.get(field_name, ("", 0.0))
        if not value:
            continue
        amount = parse_amount(value)
        if amount is None or not math.isfinite(amount):
            _add_issue(
                issues,
                rules,
                severity=Severity.ERROR,
                code="INVALID_AMOUNT",
                message=f"Field '{field_name}' does not contain a valid monetary amount: '{value}'.",
                field_name=field_name,
                rule=f"amount_numeric:{field_name}",
            )
            continue
        parsed_amounts[field_name] = amount
        rules.append(
            RuleResult(
                rule=f"amount_numeric:{field_name}",
                passed=True,
                message=f"Field '{field_name}' parsed as {amount:.2f}.",
                field=field_name,
            )
        )
        if amount < 0:
            _add_issue(
                issues,
                rules,
                severity=Severity.WARNING,
                code="NEGATIVE_AMOUNT",
                message=f"Field '{field_name}' is negative ({amount:.2f}); confirm this is intentional.",
                field_name=field_name,
            )

    # --- Monetary consistency --------------------------------------------
    subtotal = parsed_amounts.get("subtotal")
    tax = parsed_amounts.get("tax_amount")
    total = parsed_amounts.get("total_amount")
    if subtotal is not None and tax is not None and total is not None:
        difference = abs((subtotal + tax) - total)
        if difference <= MONEY_TOLERANCE:
            rules.append(
                RuleResult(
                    rule="math_consistency",
                    passed=True,
                    message=(
                        f"Subtotal + tax equals total within tolerance "
                        f"(difference {difference:.2f})."
                    ),
                )
            )
        else:
            _add_issue(
                issues,
                rules,
                severity=Severity.ERROR,
                code="MATH_MISMATCH",
                message=(
                    "Monetary totals are inconsistent: "
                    f"subtotal {subtotal:.2f} + tax {tax:.2f} = "
                    f"{subtotal + tax:.2f}, but total is {total:.2f} "
                    f"(difference {difference:.2f}, tolerance {MONEY_TOLERANCE:.2f})."
                ),
                rule="math_consistency",
            )
    elif total is not None and (subtotal is None or tax is None):
        missing = [
            name for name in ("subtotal", "tax_amount") if name not in parsed_amounts
        ]
        _add_issue(
            issues,
            rules,
            severity=Severity.WARNING,
            code="MATH_CHECK_SKIPPED",
            message=(
                "Monetary consistency could not be verified because "
                f"{', '.join(missing)} is missing or invalid."
            ),
            rule="math_consistency",
        )

    # --- Confidence gate --------------------------------------------------
    low_confidence: list[str] = []
    for field_name, (value, confidence) in sorted(normalised.items()):
        if not value:
            continue
        if confidence < threshold:
            low_confidence.append(field_name)
            _add_issue(
                issues,
                rules,
                severity=Severity.ERROR,
                code="LOW_CONFIDENCE_FIELD",
                message=(
                    f"Field '{field_name}' confidence {confidence:.3f} is below "
                    f"the required threshold {threshold:.3f}."
                ),
                field_name=field_name,
            )
    if normalised:
        rules.append(
            RuleResult(
                rule="field_confidence",
                passed=not low_confidence,
                message=(
                    "All field confidences meet the threshold."
                    if not low_confidence
                    else "Low-confidence fields: " + ", ".join(low_confidence)
                ),
            )
        )

    # The document type selects which schema and mandatory rules apply, so an
    # uncertain classification must never be auto-verified. A reviewer
    # confirming or correcting the type sets the confidence to 1.0.
    if classification_confidence is not None:
        if classification_confidence < threshold:
            _add_issue(
                issues,
                rules,
                severity=Severity.ERROR,
                code="LOW_CLASSIFICATION_CONFIDENCE",
                message=(
                    f"Document type {document_type.value} was predicted with "
                    f"confidence {classification_confidence:.3f}, below "
                    f"{threshold:.3f}; confirm or correct the document type."
                ),
                rule="classification_confidence",
            )
        else:
            rules.append(
                RuleResult(
                    rule="classification_confidence",
                    passed=True,
                    message=(
                        f"Document type confidence {classification_confidence:.3f} "
                        "meets the threshold."
                    ),
                )
            )

    # Keep errors before warnings, then by field name for stable responses.
    issues.sort(
        key=lambda issue: (
            0 if issue.severity == Severity.ERROR else 1,
            issue.field or "",
            issue.code,
        )
    )
    is_valid = not any(issue.severity == Severity.ERROR for issue in issues)
    status = DocumentStatus.VERIFIED if is_valid else DocumentStatus.NEEDS_REVIEW
    duration_ms = max(0, int(round((time.perf_counter() - started) * 1000)))

    logger.info(
        "Validation for %s: %s (%d errors, %d warnings)",
        document_type.value,
        status.value,
        sum(1 for issue in issues if issue.severity == Severity.ERROR),
        sum(1 for issue in issues if issue.severity == Severity.WARNING),
    )
    return ValidationResult(
        status=status,
        is_valid=is_valid,
        issues=issues,
        rules=rules,
        confidence_threshold=threshold,
        validation_duration_ms=duration_ms,
    )
