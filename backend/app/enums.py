"""Shared domain enumerations.

Keeping these in a dependency-free module avoids circular imports between the
ORM, the Pydantic schemas, and the pipeline stages.
"""

from __future__ import annotations

from enum import Enum


class DocumentType(str, Enum):
    """Document classes supported by the classifier."""

    INVOICE = "INVOICE"
    RECEIPT = "RECEIPT"
    APPLICATION_FORM = "APPLICATION_FORM"
    IDENTITY_DOC = "IDENTITY_DOC"


class DocumentStatus(str, Enum):
    """Lifecycle state of a processed document."""

    PROCESSING = "PROCESSING"
    VERIFIED = "VERIFIED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    FAILED = "FAILED"


class FieldSource(str, Enum):
    """Where an extracted field value came from."""

    LAYOUTLM = "LAYOUTLM"
    HEURISTIC = "HEURISTIC"
    #: LayoutLMv3 and the heuristic extractor independently agreed.
    ENSEMBLE = "ENSEMBLE"
    HUMAN = "HUMAN"
    SCHEMA = "SCHEMA"


class Severity(str, Enum):
    """Validation issue severity."""

    ERROR = "error"
    WARNING = "warning"


#: Canonical structured fields emitted by the extractor. Human review is
#: restricted to this list so exports and rules stay predictable.
EXTRACTABLE_FIELDS: tuple[str, ...] = (
    "invoice_number",
    "vendor_name",
    "customer_name",
    "date",
    "subtotal",
    "tax_amount",
    "total_amount",
    "id_number",
)

#: Canonical schema fields for each document type. The extractor always emits
#: one entry per field so reviewers can supply values that OCR missed; values
#: that were not detected are present with an empty value and SCHEMA source.
SCHEMA_FIELDS_BY_TYPE: dict[DocumentType, tuple[str, ...]] = {
    DocumentType.INVOICE: (
        "invoice_number",
        "vendor_name",
        "customer_name",
        "date",
        "subtotal",
        "tax_amount",
        "total_amount",
    ),
    DocumentType.RECEIPT: (
        "vendor_name",
        "date",
        "subtotal",
        "tax_amount",
        "total_amount",
    ),
    DocumentType.APPLICATION_FORM: ("customer_name", "date", "id_number"),
    DocumentType.IDENTITY_DOC: ("customer_name", "date", "id_number"),
}

#: Fields that participate in the monetary consistency rule.
AMOUNT_FIELDS: tuple[str, ...] = ("subtotal", "tax_amount", "total_amount")

#: Fields whose values are calendar dates.
DATE_FIELDS: tuple[str, ...] = ("date",)
