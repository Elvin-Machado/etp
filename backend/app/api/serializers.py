"""ORM-to-Pydantic serialisation helpers used by the API layer."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from app.config import settings
from app.database import DocumentRecord, ValidationLog
from app.enums import (
    SCHEMA_FIELDS_BY_TYPE,
    DocumentStatus,
    DocumentType,
    FieldSource,
    Severity,
)
from app.schemas import (
    DocumentDetail,
    DocumentSummary,
    ExtractedFieldResponse,
    RuleResultSchema,
    ValidationIssueSchema,
    ValidationResponse,
)


def ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def build_file_url(path: str | Path | None) -> str | None:
    if not path:
        return None
    try:
        relative = Path(path).resolve().relative_to(settings.upload_dir.resolve())
    except (ValueError, OSError):
        return None
    return f"/files/{relative.as_posix()}"


def _average_confidence(document: DocumentRecord) -> float | None:
    # Empty schema placeholders are review prompts, not extracted values.
    confidences = [field.confidence for field in document.fields if field.value.strip()]
    if not confidences:
        return None
    return round(mean(confidences), 4)


def _schema_field_names(document_type: str | None) -> tuple[str, ...]:
    if not document_type:
        return ()
    try:
        parsed = DocumentType(document_type)
    except ValueError:
        return ()
    return SCHEMA_FIELDS_BY_TYPE.get(parsed, ())


def _field_count(document: DocumentRecord) -> int:
    names = {field.field_name for field in document.fields}
    names.update(_schema_field_names(document.document_type))
    return len(names)


def validation_log_to_response(log: ValidationLog) -> ValidationResponse:
    raw_issues: list[dict[str, Any]] = []
    for entry in list(log.errors or []) + list(log.warnings or []):
        if isinstance(entry, dict):
            raw_issues.append(entry)
    raw_issues.sort(
        key=lambda item: (
            0 if item.get("severity") == Severity.ERROR.value else 1,
            item.get("field") or "",
            item.get("code") or "",
        )
    )
    issues = [ValidationIssueSchema.model_validate(item) for item in raw_issues]
    rules = [
        RuleResultSchema.model_validate(rule)
        for rule in (log.rule_results or [])
        if isinstance(rule, dict)
    ]
    return ValidationResponse(
        status=DocumentStatus(log.status),
        is_valid=bool(log.is_valid),
        issues=issues,
        errors=[issue.message for issue in issues if issue.severity == Severity.ERROR],
        warnings=[
            issue.message for issue in issues if issue.severity == Severity.WARNING
        ],
        rules=rules,
        confidence_threshold=float(log.confidence_threshold),
        validation_duration_ms=log.validation_duration_ms,
        checked_at=ensure_utc(log.created_at) or datetime.now(UTC),
    )


def document_to_summary(document: DocumentRecord) -> DocumentSummary:
    return DocumentSummary(
        id=document.id,
        original_filename=document.original_filename,
        mime_type=document.mime_type,
        file_size=document.file_size,
        document_type=(
            DocumentType(document.document_type) if document.document_type else None
        ),
        classification_confidence=document.classification_confidence,
        status=DocumentStatus(document.status),
        processing_time_ms=document.processing_time_ms,
        page_count=document.page_count,
        field_count=_field_count(document),
        average_confidence=_average_confidence(document),
        file_url=build_file_url(document.file_path),
        preview_url=build_file_url(document.preview_image_path),
        error_message=document.error_message,
        review_notes=document.review_notes,
        reviewed_by=document.reviewed_by,
        created_at=ensure_utc(document.created_at) or datetime.now(UTC),
        updated_at=ensure_utc(document.updated_at) or datetime.now(UTC),
        reviewed_at=ensure_utc(document.reviewed_at),
    )


def document_to_detail(document: DocumentRecord) -> DocumentDetail:
    summary = document_to_summary(document)
    field_by_name = {field.field_name: field for field in document.fields}
    schema_names = _schema_field_names(document.document_type)
    schema_name_set = set(schema_names)
    extra_names = sorted(
        (name for name in field_by_name if name not in schema_name_set),
        key=lambda name: field_by_name[name].id or 0,
    )

    fields: list[ExtractedFieldResponse] = []
    for field_name in (*schema_names, *extra_names):
        field = field_by_name.get(field_name)
        if field is None:
            # Legacy or partially extracted documents still expose every schema
            # field as an empty, editable review entry.
            fields.append(
                ExtractedFieldResponse(
                    field_name=field_name,
                    value="",
                    confidence=0.0,
                    bbox=None,
                    page=1,
                    source=FieldSource.SCHEMA,
                )
            )
            continue
        fields.append(
            ExtractedFieldResponse(
                field_name=field.field_name,
                value=field.value,
                confidence=field.confidence,
                bbox=field.bbox,
                page=field.page,
                source=FieldSource(field.source),
            )
        )
    history = [
        validation_log_to_response(log)
        for log in sorted(
            document.validation_logs,
            key=lambda item: (
                ensure_utc(item.created_at) or datetime.min.replace(tzinfo=UTC)
            ),
            reverse=True,
        )
    ]
    return DocumentDetail(
        **summary.model_dump(),
        raw_text=document.raw_text,
        fields=fields,
        validation=history[0] if history else None,
        validation_history=history,
    )
