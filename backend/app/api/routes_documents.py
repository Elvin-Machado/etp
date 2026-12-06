"""Document processing, review, export, and metrics endpoints."""

from __future__ import annotations

import logging
import math
import mimetypes
import re
import time
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from app.api.serializers import document_to_detail, document_to_summary
from app.config import settings
from app.database import (
    DocumentRecord,
    ExtractedFieldRecord,
    ValidationLog,
    get_db,
    session_scope,
    utc_now,
)
from app.enums import (
    EXTRACTABLE_FIELDS,
    SCHEMA_FIELDS_BY_TYPE,
    DocumentStatus,
    DocumentType,
    FieldSource,
    Severity,
)
from app.pipeline.exporter import ExportResult, generate_csv, generate_excel
from app.pipeline.extractor import values_agree
from app.pipeline.parsing import normalise_date
from app.pipeline.runner import DocumentProcessingError, PipelineResult, run_pipeline
from app.pipeline.validator import ValidationResult, validate_document
from app.schemas import (
    BatchProcessResponse,
    DocumentDetail,
    DocumentListResponse,
    DocumentTypeUpdate,
    HumanReviewUpdate,
    MetricsResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_MAX_ERROR_LENGTH = 4000
_ALLOWED_FIELDS = frozenset(EXTRACTABLE_FIELDS)


class UploadRejected(ValueError):
    """A request-level problem with one uploaded file."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _safe_original_name(filename: str | None) -> str:
    raw = (filename or "").replace("\\", "/")
    name = Path(raw).name.strip()
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    if not name or name in {".", ".."}:
        raise UploadRejected("A filename is required for every upload", status_code=422)
    if len(name) > 255:
        name = name[:220] + Path(name).suffix[:20]
    return name


def _validate_extension(name: str) -> str:
    extension = Path(name).suffix.lower()
    if extension not in settings.allowed_extensions:
        allowed = ", ".join(settings.allowed_extensions)
        raise UploadRejected(
            f"Unsupported file extension '{extension or '(none)'}'. "
            f"Allowed extensions: {allowed}",
            status_code=415,
        )
    return extension


def _cleanup_document_dir(document_id: str) -> None:
    directory = settings.upload_dir / document_id
    if not directory.exists():
        return
    for path in sorted(directory.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            path.rmdir()
    directory.rmdir()


async def _save_upload(
    upload: UploadFile,
    destination: Path,
    *,
    max_bytes: int,
    extension: str,
) -> int:
    destination.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    try:
        with destination.open("wb") as handle:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise UploadRejected(
                        f"File exceeds the maximum upload size of "
                        f"{settings.max_upload_size_mb} MB",
                        status_code=413,
                    )
                handle.write(chunk)
        if size == 0:
            raise UploadRejected("Uploaded file is empty", status_code=400)
        if extension == ".pdf":
            with destination.open("rb") as handle:
                header = handle.read(1024)
            if b"%PDF-" not in header:
                raise UploadRejected(
                    "Uploaded file does not have a valid PDF header",
                    status_code=400,
                )
        return size
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()


def _create_document(
    db: Session,
    *,
    document_id: str,
    original_filename: str,
    destination: Path | None,
    file_size: int,
    mime_type: str | None,
) -> DocumentRecord:
    document = DocumentRecord(
        id=document_id,
        original_filename=original_filename,
        stored_filename=destination.name if destination else "",
        file_path=str(destination) if destination else "",
        file_size=file_size,
        mime_type=mime_type,
        status=DocumentStatus.PROCESSING.value,
    )
    db.add(document)
    db.commit()
    db.refresh(document)
    return document


def _create_failed_document(
    db: Session,
    *,
    document_id: str,
    original_filename: str,
    error_message: str,
    mime_type: str | None = None,
    destination: Path | None = None,
    file_size: int = 0,
) -> DocumentRecord:
    document = DocumentRecord(
        id=document_id,
        original_filename=original_filename or "unknown",
        stored_filename=destination.name if destination else "",
        file_path=str(destination) if destination else "",
        file_size=file_size,
        mime_type=mime_type,
        status=DocumentStatus.FAILED.value,
        processing_time_ms=0,
        error_message=error_message[:_MAX_ERROR_LENGTH],
    )
    db.add(document)
    db.commit()
    db.refresh(document)
    return document


def _persist_pipeline_result(
    db: Session, document: DocumentRecord, result: PipelineResult
) -> None:
    # Reprocessing is not exposed today, but making persistence idempotent keeps
    # retries and future queue workers safe.
    db.query(ExtractedFieldRecord).filter(
        ExtractedFieldRecord.document_id == document.id
    ).delete(synchronize_session=False)

    for field in result.fields.fields.values():
        confidence = max(0.0, min(1.0, field.confidence))
        db.add(
            ExtractedFieldRecord(
                document_id=document.id,
                field_name=field.field_name,
                value=field.value,
                confidence=confidence,
                bbox=list(field.bbox) if field.bbox else None,
                page=field.page,
                source=field.source.value,
                machine_value=field.value,
                machine_confidence=confidence,
                machine_source=field.source.value,
            )
        )

    errors = [
        issue.to_dict()
        for issue in result.validation.issues
        if issue.severity == Severity.ERROR
    ]
    warnings = [
        issue.to_dict()
        for issue in result.validation.issues
        if issue.severity == Severity.WARNING
    ]
    db.add(
        ValidationLog(
            document_id=document.id,
            status=result.validation.status.value,
            is_valid=result.validation.is_valid,
            errors=errors,
            warnings=warnings,
            rule_results=[rule.to_dict() for rule in result.validation.rules],
            confidence_threshold=result.validation.confidence_threshold,
            validation_duration_ms=result.validation.validation_duration_ms,
        )
    )

    document.document_type = result.document_type.value
    document.classification_confidence = result.classification.confidence
    document.status = result.validation.status.value
    document.processing_time_ms = result.processing_time_ms
    document.page_count = result.page_count
    document.raw_text = result.raw_text
    document.preview_image_path = (
        str(result.preview_image_path) if result.preview_image_path else None
    )
    document.error_message = None
    document.updated_at = utc_now()
    db.commit()


def _mark_failed(
    db: Session,
    document: DocumentRecord,
    message: str,
    *,
    processing_time_ms: int | None = None,
) -> None:
    try:
        db.rollback()
        document.status = DocumentStatus.FAILED.value
        document.error_message = message[:_MAX_ERROR_LENGTH]
        if processing_time_ms is not None:
            document.processing_time_ms = max(0, processing_time_ms)
        document.updated_at = utc_now()
        db.commit()
    except Exception:  # pragma: no cover - last-resort DB failure
        db.rollback()
        logger.exception("Could not mark document %s as failed", document.id)


def _load_document(db: Session, document_id: str) -> DocumentRecord | None:
    statement = (
        select(DocumentRecord)
        .where(DocumentRecord.id == document_id)
        .options(
            selectinload(DocumentRecord.fields),
            selectinload(DocumentRecord.validation_logs),
        )
    )
    return db.scalars(statement).first()


def _add_validation_log(
    db: Session, document: DocumentRecord, validation: ValidationResult
) -> ValidationLog:
    log = ValidationLog(
        document_id=document.id,
        status=validation.status.value,
        is_valid=validation.is_valid,
        errors=[
            issue.to_dict()
            for issue in validation.issues
            if issue.severity == Severity.ERROR
        ],
        warnings=[
            issue.to_dict()
            for issue in validation.issues
            if issue.severity == Severity.WARNING
        ],
        rule_results=[rule.to_dict() for rule in validation.rules],
        confidence_threshold=validation.confidence_threshold,
        validation_duration_ms=validation.validation_duration_ms,
    )
    db.add(log)
    return log


@router.post(
    "/documents/process",
    response_model=BatchProcessResponse,
    summary="Upload and process one or more documents",
)
async def process_documents(
    files: Annotated[
        list[UploadFile],
        File(description="PDF or image files to process (single or batch)"),
    ],
    db: Session = Depends(get_db),
) -> BatchProcessResponse:
    if not files:
        raise HTTPException(status_code=422, detail="At least one file is required")
    if len(files) > settings.max_batch_size:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Batch contains {len(files)} files; maximum is "
                f"{settings.max_batch_size}"
            ),
        )

    batch_started = time.perf_counter()
    results: list[DocumentDetail] = []
    processed_count = 0
    failed_count = 0

    for upload in files:
        document_id = str(uuid.uuid4())
        original_name = "unknown"
        destination: Path | None = None
        file_size = 0
        mime_type = upload.content_type or "application/octet-stream"
        file_started = time.perf_counter()

        try:
            original_name = _safe_original_name(upload.filename)
            extension = _validate_extension(original_name)
            if mime_type == "application/octet-stream":
                mime_type = mimetypes.guess_type(original_name)[0] or mime_type
            destination = settings.upload_dir / document_id / f"source{extension}"
            file_size = await _save_upload(
                upload,
                destination,
                max_bytes=settings.max_upload_size_bytes,
                extension=extension,
            )
            document = _create_document(
                db,
                document_id=document_id,
                original_filename=original_name,
                destination=destination,
                file_size=file_size,
                mime_type=mime_type,
            )
        except UploadRejected as exc:
            await upload.close()
            _cleanup_document_dir(document_id)
            stored_path = (
                destination
                if destination is not None and destination.exists()
                else None
            )
            document = _create_failed_document(
                db,
                document_id=document_id,
                original_filename=original_name,
                error_message=str(exc),
                mime_type=mime_type,
                destination=stored_path,
                file_size=file_size if stored_path else 0,
            )
            results.append(document_to_detail(document))
            failed_count += 1
            logger.warning("Rejected upload %s: %s", original_name, exc)
            continue
        except Exception as exc:
            await upload.close()
            _cleanup_document_dir(document_id)
            logger.exception("Could not store upload %s", original_name)
            _create_failed_document(
                db,
                document_id=document_id,
                original_filename=original_name,
                error_message=f"Upload could not be stored: {exc}",
                mime_type=mime_type,
            )
            loaded = _load_document(db, document_id)
            if loaded is not None:
                results.append(document_to_detail(loaded))
            failed_count += 1
            continue

        try:
            pipeline_result = await run_in_threadpool(
                run_pipeline,
                destination,
                settings.upload_dir / document_id / "processed",
                original_filename=original_name,
                settings=settings,
            )
            _persist_pipeline_result(db, document, pipeline_result)
            processed_count += 1
            logger.info(
                "Processed document %s (%s) as %s in %d ms",
                document.id,
                original_name,
                pipeline_result.validation.status.value,
                pipeline_result.processing_time_ms,
            )
        except DocumentProcessingError as exc:
            elapsed = int(round((time.perf_counter() - file_started) * 1000))
            _mark_failed(db, document, str(exc), processing_time_ms=elapsed)
            failed_count += 1
            logger.warning("Processing failed for %s: %s", original_name, exc)
        except Exception as exc:  # pragma: no cover - defensive
            elapsed = int(round((time.perf_counter() - file_started) * 1000))
            _mark_failed(
                db,
                document,
                f"Unexpected processing error: {exc}",
                processing_time_ms=elapsed,
            )
            failed_count += 1
            logger.exception("Unexpected failure processing %s", original_name)

        db.expire_all()
        loaded = _load_document(db, document.id)
        if loaded is None:
            raise HTTPException(
                status_code=500, detail="Document record disappeared while processing"
            )
        results.append(document_to_detail(loaded))
    total_ms = int(round((time.perf_counter() - batch_started) * 1000))
    logger.info(
        "Batch complete: %d processed, %d failed, %d ms",
        processed_count,
        failed_count,
        total_ms,
    )
    return BatchProcessResponse(
        documents=results,
        processed_count=processed_count,
        failed_count=failed_count,
        total_processing_time_ms=total_ms,
    )


@router.get(
    "/documents",
    response_model=DocumentListResponse,
    summary="List processed documents",
)
def list_documents(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: DocumentStatus | None = Query(default=None, alias="status"),
    document_type: DocumentType | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_db),
) -> DocumentListResponse:
    filters = []
    if status_filter is not None:
        filters.append(DocumentRecord.status == status_filter.value)
    if document_type is not None:
        filters.append(DocumentRecord.document_type == document_type.value)
    if search:
        filters.append(
            DocumentRecord.original_filename.contains(search, autoescape=True)
        )

    base = select(DocumentRecord)
    if filters:
        base = base.where(*filters)

    total = int(
        db.scalar(select(func.count()).select_from(base.order_by(None).subquery())) or 0
    )
    statement = (
        base.options(selectinload(DocumentRecord.fields))
        .order_by(DocumentRecord.created_at.desc(), DocumentRecord.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    documents = list(db.scalars(statement).all())
    pages = math.ceil(total / page_size) if total else 0
    return DocumentListResponse(
        items=[document_to_summary(document) for document in documents],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@router.get(
    "/documents/{doc_id}",
    response_model=DocumentDetail,
    summary="Get a document with fields and validation history",
)
def get_document(doc_id: str, db: Session = Depends(get_db)) -> DocumentDetail:
    document = _load_document(db, doc_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return document_to_detail(document)


@router.patch(
    "/documents/{doc_id}/review",
    response_model=DocumentDetail,
    summary="Apply human corrections and re-run validation",
)
def review_document(
    doc_id: str,
    payload: HumanReviewUpdate,
    db: Session = Depends(get_db),
) -> DocumentDetail:
    document = _load_document(db, doc_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.status == DocumentStatus.PROCESSING.value:
        raise HTTPException(
            status_code=409,
            detail="Document is still processing and cannot be reviewed yet",
        )

    normalised_updates = []
    unknown_fields: set[str] = set()
    for update in payload.fields:
        field_name = update.field_name.strip().lower()
        if field_name not in _ALLOWED_FIELDS:
            unknown_fields.add(field_name)
            continue
        normalised_updates.append((field_name, update))
    if unknown_fields:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Unknown field name(s) in review payload",
                "unknown_fields": sorted(unknown_fields),
                "allowed_fields": sorted(_ALLOWED_FIELDS),
            },
        )

    if payload.document_type is not None:
        _apply_document_type(db, document, payload.document_type)
    target_type_value = document.document_type
    if not target_type_value:
        raise HTTPException(
            status_code=422,
            detail=(
                "The document type is unknown. Provide 'document_type' in the "
                "review payload so validation rules can be applied."
            ),
        )
    target_type = DocumentType(target_type_value)

    existing = {
        field.field_name: field
        for field in db.scalars(
            select(ExtractedFieldRecord).where(
                ExtractedFieldRecord.document_id == document.id
            )
        ).all()
    }

    for field_name, update in normalised_updates:
        value = update.value.strip()
        current = existing.get(field_name)
        if not value:
            if current is not None:
                db.delete(current)
            continue
        if field_name == "date":
            value = normalise_date(value) or value
        if current is None:
            db.add(
                ExtractedFieldRecord(
                    document_id=document.id,
                    field_name=field_name,
                    value=value,
                    confidence=max(0.0, min(1.0, update.confidence)),
                    bbox=None,
                    page=1,
                    source=FieldSource.HUMAN.value,
                )
            )
        else:
            current.value = value
            current.confidence = max(0.0, min(1.0, update.confidence))
            current.source = FieldSource.HUMAN.value
            current.bbox = None
            current.updated_at = utc_now()

    db.flush()
    refreshed_fields = list(
        db.scalars(
            select(ExtractedFieldRecord).where(
                ExtractedFieldRecord.document_id == document.id
            )
        ).all()
    )
    field_map = {field.field_name: field for field in refreshed_fields}

    # Submitting a review means a person has looked at the document and its
    # displayed type, so the type is now human-confirmed.
    document.classification_confidence = 1.0
    validation = validate_document(
        target_type,
        field_map,
        classification_confidence=document.classification_confidence,
        settings=settings,
    )
    _add_validation_log(db, document, validation)

    document.status = validation.status.value
    document.error_message = None
    if payload.review_notes is not None:
        document.review_notes = payload.review_notes.strip() or None
    if payload.reviewer is not None:
        document.reviewed_by = payload.reviewer.strip() or None
    document.reviewed_at = utc_now()
    document.updated_at = utc_now()
    db.commit()

    db.expire_all()
    loaded = _load_document(db, document.id)
    if loaded is None:  # pragma: no cover - impossible after commit
        raise HTTPException(status_code=500, detail="Document could not be reloaded")
    return document_to_detail(loaded)


def _apply_document_type(
    db: Session, document: DocumentRecord, document_type: DocumentType
) -> None:
    """Set a human-confirmed document type and tidy schema placeholders.

    Empty fields that belong only to the previous type's schema are removed;
    non-empty values are kept so nothing a reviewer may need is lost. The new
    type's schema fields appear as empty placeholders in the API response.
    """

    document.document_type = document_type.value
    document.classification_confidence = 1.0
    allowed = set(SCHEMA_FIELDS_BY_TYPE.get(document_type, ()))
    for record in db.scalars(
        select(ExtractedFieldRecord).where(
            ExtractedFieldRecord.document_id == document.id
        )
    ).all():
        if record.field_name not in allowed and not record.value.strip():
            db.delete(record)
    db.flush()


@router.patch(
    "/documents/{doc_id}/type",
    response_model=DocumentDetail,
    summary="Correct or confirm the document type and re-run validation",
)
def update_document_type(
    doc_id: str,
    payload: DocumentTypeUpdate,
    db: Session = Depends(get_db),
) -> DocumentDetail:
    document = _load_document(db, doc_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.status in (
        DocumentStatus.PROCESSING.value,
        DocumentStatus.FAILED.value,
    ):
        raise HTTPException(
            status_code=409,
            detail="Only processed documents can have their type changed",
        )

    _apply_document_type(db, document, payload.document_type)
    field_map = {
        record.field_name: record
        for record in db.scalars(
            select(ExtractedFieldRecord).where(
                ExtractedFieldRecord.document_id == document.id
            )
        ).all()
    }
    validation = validate_document(
        payload.document_type,
        field_map,
        classification_confidence=document.classification_confidence,
        settings=settings,
    )
    _add_validation_log(db, document, validation)
    document.status = validation.status.value
    document.updated_at = utc_now()
    db.commit()

    db.expire_all()
    loaded = _load_document(db, document.id)
    if loaded is None:  # pragma: no cover - impossible after commit
        raise HTTPException(status_code=500, detail="Document could not be reloaded")
    return document_to_detail(loaded)


def _unlink_generated_file(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:  # pragma: no cover - filesystem race
        logger.warning("Could not remove generated export %s", path)


def _run_export(export_format: str) -> ExportResult:
    with session_scope() as export_db:
        if export_format == "csv":
            return generate_csv(export_db, settings=settings)
        return generate_excel(export_db, settings=settings)


@router.get(
    "/export/csv",
    response_class=FileResponse,
    summary="Download verified documents as CSV",
)
async def export_csv() -> FileResponse:
    result = await run_in_threadpool(_run_export, "csv")
    return FileResponse(
        path=result.path,
        media_type="text/csv; charset=utf-8",
        filename=result.path.name,
        background=BackgroundTask(_unlink_generated_file, result.path),
    )


@router.get(
    "/export/excel",
    response_class=FileResponse,
    summary="Download verified documents as Excel",
)
async def export_excel() -> FileResponse:
    result = await run_in_threadpool(_run_export, "xlsx")
    return FileResponse(
        path=result.path,
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        filename=result.path.name,
        background=BackgroundTask(_unlink_generated_file, result.path),
    )


@router.get(
    "/metrics",
    response_model=MetricsResponse,
    summary="Operational and business-value metrics",
)
def get_metrics(db: Session = Depends(get_db)) -> MetricsResponse:
    """Operational KPIs that separate automation from human effort.

    * ``auto_verified_count`` documents passed every rule without a person.
    * ``human_verified_count`` documents became VERIFIED through review.
    * ``ai_field_accuracy`` is measured on reviewed documents: the share of
      final field values that the pipeline had already extracted correctly.
    * Time saved credits a full manual entry for auto-verified documents and,
      for reviewed documents, only the fraction of fields the AI got right.
    """

    status_rows = db.execute(
        select(DocumentRecord.status, func.count()).group_by(DocumentRecord.status)
    ).all()
    counts = {str(status_value): int(count) for status_value, count in status_rows}
    total_documents = sum(counts.values())
    verified = counts.get(DocumentStatus.VERIFIED.value, 0)
    needs_review = counts.get(DocumentStatus.NEEDS_REVIEW.value, 0)
    failed = counts.get(DocumentStatus.FAILED.value, 0)
    processing = counts.get(DocumentStatus.PROCESSING.value, 0)
    total_processed = verified + needs_review
    finished = total_documents - processing

    auto_verified = int(
        db.scalar(
            select(func.count())
            .select_from(DocumentRecord)
            .where(
                DocumentRecord.status == DocumentStatus.VERIFIED.value,
                DocumentRecord.reviewed_at.is_(None),
            )
        )
        or 0
    )
    human_verified = verified - auto_verified

    successful = (DocumentStatus.VERIFIED.value, DocumentStatus.NEEDS_REVIEW.value)
    avg_processing_time = db.scalar(
        select(func.avg(DocumentRecord.processing_time_ms)).where(
            DocumentRecord.status.in_(successful),
            DocumentRecord.processing_time_ms.is_not(None),
        )
    )

    # Machine output only: human-entered values (confidence 1.0) are excluded.
    machine_fields = db.execute(
        select(
            ExtractedFieldRecord.machine_confidence,
            ExtractedFieldRecord.machine_source,
        )
        .join(DocumentRecord, DocumentRecord.id == ExtractedFieldRecord.document_id)
        .where(
            DocumentRecord.status.in_(successful),
            ExtractedFieldRecord.machine_value.is_not(None),
            func.trim(ExtractedFieldRecord.machine_value) != "",
        )
    ).all()
    total_fields = len(machine_fields)
    avg_field_confidence = (
        sum(float(row[0] or 0.0) for row in machine_fields) / total_fields
        if total_fields
        else 0.0
    )
    fields_by_source: dict[str, int] = {}
    for _, source in machine_fields:
        key = str(source or "UNKNOWN")
        fields_by_source[key] = fields_by_source.get(key, 0) + 1

    # Field-level AI accuracy on human-reviewed, verified documents.
    reviewed_rows = db.execute(
        select(
            ExtractedFieldRecord.document_id,
            ExtractedFieldRecord.field_name,
            ExtractedFieldRecord.value,
            ExtractedFieldRecord.machine_value,
        )
        .join(DocumentRecord, DocumentRecord.id == ExtractedFieldRecord.document_id)
        .where(
            DocumentRecord.status == DocumentStatus.VERIFIED.value,
            DocumentRecord.reviewed_at.is_not(None),
            func.trim(ExtractedFieldRecord.value) != "",
        )
    ).all()
    per_document: dict[str, list[bool]] = {}
    for document_id, field_name, value, machine_value in reviewed_rows:
        correct = bool(machine_value) and values_agree(
            field_name, str(machine_value), str(value)
        )
        per_document.setdefault(str(document_id), []).append(correct)
    reviewed_field_count = sum(len(items) for items in per_document.values())
    correct_field_count = sum(sum(items) for items in per_document.values())
    ai_field_accuracy = (
        correct_field_count / reviewed_field_count if reviewed_field_count else 0.0
    )

    type_rows = db.execute(
        select(DocumentRecord.document_type, func.count())
        .where(DocumentRecord.document_type.is_not(None))
        .group_by(DocumentRecord.document_type)
    ).all()
    documents_by_type = {
        str(doc_type): int(count) for doc_type, count in type_rows if doc_type
    }

    minutes_per_document = settings.manual_minutes_per_document
    reviewed_credit = sum(
        sum(items) / len(items) for items in per_document.values() if items
    )
    manual_minutes = round(
        (auto_verified + reviewed_credit) * minutes_per_document, 2
    )

    def rate(numerator: int, denominator: int) -> float:
        return round(numerator / denominator, 4) if denominator else 0.0

    return MetricsResponse(
        total_documents=total_documents,
        total_processed=total_processed,
        verified_count=verified,
        auto_verified_count=auto_verified,
        human_verified_count=human_verified,
        needs_review_count=needs_review,
        failed_count=failed,
        processing_count=processing,
        verified_rate=rate(verified, total_processed),
        needs_review_rate=rate(needs_review, total_processed),
        straight_through_processing_rate=rate(auto_verified, finished),
        avg_processing_time_ms=round(float(avg_processing_time or 0.0), 2),
        avg_field_confidence=round(avg_field_confidence, 4),
        total_fields_extracted=total_fields,
        fields_by_source=fields_by_source,
        ai_field_accuracy=round(ai_field_accuracy, 4),
        reviewed_field_count=reviewed_field_count,
        documents_by_type=documents_by_type,
        manual_minutes_per_document=minutes_per_document,
        estimated_manual_minutes_saved=manual_minutes,
        estimated_manual_hours_saved=round(manual_minutes / 60.0, 2),
        confidence_threshold=settings.confidence_threshold,
        generated_at=utc_now(),
    )
