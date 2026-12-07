"""Pydantic v2 request/response models for the public API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.enums import DocumentStatus, DocumentType, FieldSource, Severity


def _validate_bbox(value: list[int]) -> list[int]:
    if len(value) != 4:
        raise ValueError("bbox must contain exactly four integers [x0, y0, x1, y1]")
    x0, y0, x1, y1 = (int(coordinate) for coordinate in value)
    if not all(0 <= coordinate <= 1000 for coordinate in (x0, y0, x1, y1)):
        raise ValueError("bbox coordinates must be normalised to the 0-1000 range")
    if x1 < x0 or y1 < y0:
        raise ValueError("bbox must satisfy x1 >= x0 and y1 >= y0")
    return [x0, y0, x1, y1]


class BoundingBox(BaseModel):
    """LayoutLMv3-style bounding box normalised to 0-1000."""

    x0: int = Field(ge=0, le=1000)
    y0: int = Field(ge=0, le=1000)
    x1: int = Field(ge=0, le=1000)
    y1: int = Field(ge=0, le=1000)

    @model_validator(mode="after")
    def _ordered(self) -> BoundingBox:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("bbox must satisfy x1 >= x0 and y1 >= y0")
        return self

    def as_list(self) -> list[int]:
        return [self.x0, self.y0, self.x1, self.y1]


class ExtractedFieldResponse(BaseModel):
    """A structured field extracted by LayoutLMv3 or the heuristic mapper."""

    model_config = ConfigDict(from_attributes=True)

    field_name: str
    value: str
    confidence: float = Field(ge=0.0, le=1.0)
    bbox: list[int] | None = None
    page: int = Field(default=1, ge=1)
    source: FieldSource

    @field_validator("bbox")
    @classmethod
    def _bbox(cls, value: list[int] | None) -> list[int] | None:
        return None if value is None else _validate_bbox(value)


class ValidationIssueSchema(BaseModel):
    severity: Severity
    code: str
    field: str | None = None
    message: str


class RuleResultSchema(BaseModel):
    rule: str
    passed: bool
    message: str
    field: str | None = None


class ValidationResponse(BaseModel):
    """Result of the deterministic validation engine."""

    status: DocumentStatus
    is_valid: bool
    issues: list[ValidationIssueSchema] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    rules: list[RuleResultSchema] = Field(default_factory=list)
    confidence_threshold: float = Field(ge=0.0, le=1.0)
    validation_duration_ms: int | None = Field(default=None, ge=0)
    checked_at: datetime


class DocumentSummary(BaseModel):
    """Compact document representation used by list endpoints."""

    id: str
    original_filename: str
    mime_type: str | None = None
    file_size: int = Field(ge=0)
    document_type: DocumentType | None = None
    classification_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    status: DocumentStatus
    processing_time_ms: int | None = Field(default=None, ge=0)
    page_count: int = Field(default=0, ge=0)
    field_count: int = Field(default=0, ge=0)
    average_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    file_url: str | None = None
    preview_url: str | None = None
    error_message: str | None = None
    review_notes: str | None = None
    reviewed_by: str | None = None
    created_at: datetime
    updated_at: datetime
    reviewed_at: datetime | None = None


class DocumentDetail(DocumentSummary):
    """Full document representation including fields and validation history."""

    raw_text: str | None = None
    fields: list[ExtractedFieldResponse] = Field(default_factory=list)
    validation: ValidationResponse | None = None
    validation_history: list[ValidationResponse] = Field(default_factory=list)


class DocumentListResponse(BaseModel):
    items: list[DocumentSummary]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    pages: int = Field(ge=0)


class BatchProcessResponse(BaseModel):
    documents: list[DocumentDetail]
    processed_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    total_processing_time_ms: int = Field(ge=0)


class HumanFieldUpdate(BaseModel):
    """A single human correction for an extracted field."""

    field_name: str = Field(min_length=1, max_length=64)
    value: str = Field(default="", max_length=10_000)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class HumanReviewUpdate(BaseModel):
    """Payload for a human-in-the-loop review."""

    fields: list[HumanFieldUpdate] = Field(min_length=1, max_length=32)
    document_type: DocumentType | None = None
    review_notes: str | None = Field(default=None, max_length=5_000)
    reviewer: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _unique_fields(self) -> HumanReviewUpdate:
        names = [field.field_name.strip().lower() for field in self.fields]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise ValueError(f"Duplicate field updates: {', '.join(duplicates)}")
        return self


class DocumentTypeUpdate(BaseModel):
    """Payload for correcting or confirming a document's type."""

    document_type: DocumentType


class MetricsResponse(BaseModel):
    """Operational and business-value metrics."""

    total_documents: int = Field(ge=0)
    total_processed: int = Field(ge=0)
    verified_count: int = Field(ge=0)
    auto_verified_count: int = Field(ge=0)
    human_verified_count: int = Field(ge=0)
    needs_review_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    processing_count: int = Field(ge=0)
    verified_rate: float = Field(ge=0.0, le=1.0)
    needs_review_rate: float = Field(ge=0.0, le=1.0)
    straight_through_processing_rate: float = Field(ge=0.0, le=1.0)
    avg_processing_time_ms: float = Field(ge=0.0)
    avg_field_confidence: float = Field(ge=0.0, le=1.0)
    total_fields_extracted: int = Field(ge=0)
    fields_by_source: dict[str, int] = Field(default_factory=dict)
    ai_field_accuracy: float = Field(ge=0.0, le=1.0)
    reviewed_field_count: int = Field(ge=0)
    documents_by_type: dict[str, int] = Field(default_factory=dict)
    manual_minutes_per_document: float = Field(ge=0.0)
    estimated_manual_minutes_saved: float = Field(ge=0.0)
    estimated_manual_hours_saved: float = Field(ge=0.0)
    confidence_threshold: float = Field(ge=0.0, le=1.0)
    generated_at: datetime


class HealthResponse(BaseModel):
    status: str
    version: str
    database: str
    layoutlm_enabled: bool
    checkpoint_available: bool
    extraction_model_loaded: bool = False
    classifier_model_loaded: bool = False
    extraction_mode: str = "heuristics-only"
    model_error: str | None = None


class ErrorResponse(BaseModel):
    detail: str
    code: str | None = None
    context: dict[str, Any] | None = None


class SearchFieldValue(BaseModel):
    field_name: str
    value: str


class SearchResult(BaseModel):
    """One document matching a search query, with the line that matched."""

    document: DocumentSummary
    score: float = Field(ge=0.0, le=1.0)
    snippet: str
    matched_field: str | None = None
    match_type: str
    key_fields: list[SearchFieldValue] = Field(default_factory=list)


class SearchResponse(BaseModel):
    query: str
    mode: str
    total: int = Field(ge=0)
    items: list[SearchResult] = Field(default_factory=list)
