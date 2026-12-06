"""End-to-end pipeline orchestration for a single document."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Settings, get_settings
from app.enums import DocumentType
from app.pipeline.classifier import ClassificationResult, classify_document
from app.pipeline.extractor import ExtractionResult, get_extractor
from app.pipeline.ocr_engine import DocumentOCR, extract_document
from app.pipeline.preprocess import PreprocessResult, preprocess_document
from app.pipeline.validator import ValidationResult, validate_document

logger = logging.getLogger(__name__)


class DocumentProcessingError(RuntimeError):
    """Raised when a document cannot complete the processing pipeline."""

    def __init__(self, stage: str, message: str) -> None:
        super().__init__(f"{stage}: {message}")
        self.stage = stage
        self.message = message


@dataclass(slots=True)
class PipelineResult:
    document_type: DocumentType
    classification: ClassificationResult
    fields: ExtractionResult
    validation: ValidationResult
    raw_text: str
    page_count: int
    processing_time_ms: int
    preview_image_path: Path | None
    preprocess_result: PreprocessResult
    ocr: DocumentOCR
    notes: list[str] = field(default_factory=list)

    @property
    def model_used(self) -> bool:
        return self.fields.model_used


def run_pipeline(
    source_path: Path,
    output_dir: Path,
    *,
    original_filename: str | None = None,
    settings: Settings | None = None,
) -> PipelineResult:
    """Run preprocessing, OCR, classification, extraction, and validation."""

    cfg = settings or get_settings()
    started = time.perf_counter()
    source_path = Path(source_path)
    output_dir = Path(output_dir)
    filename = original_filename or source_path.name

    logger.info("Starting pipeline for %s", filename)
    try:
        preprocess_result = preprocess_document(source_path, output_dir, settings=cfg)
    except Exception as exc:
        raise DocumentProcessingError("preprocessing", str(exc)) from exc

    try:
        ocr = extract_document(preprocess_result.pages, settings=cfg)
    except Exception as exc:
        raise DocumentProcessingError("ocr", str(exc)) from exc

    page_images = {
        page.page_number: page.image_path for page in preprocess_result.pages
    }
    classification = classify_document(
        ocr.text,
        filename=filename,
        ocr=ocr,
        page_images=page_images,
        settings=cfg,
    )
    try:
        extraction = get_extractor(cfg).extract(
            ocr, page_images, classification.document_type
        )
    except Exception as exc:
        raise DocumentProcessingError("extraction", str(exc)) from exc

    try:
        validation = validate_document(
            classification.document_type,
            extraction.fields,
            classification_confidence=classification.confidence,
            settings=cfg,
        )
    except Exception as exc:
        raise DocumentProcessingError("validation", str(exc)) from exc

    elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
    preview = preprocess_result.pages[0].image_path if preprocess_result.pages else None
    notes = list(extraction.notes)
    if classification.method != "keywords":
        notes.append(
            f"Document type predicted by {classification.method} "
            f"(confidence {classification.confidence:.3f})."
        )
    if not any(field.value.strip() for field in extraction.fields.values()):
        notes.append(
            "No structured field values were detected; empty schema fields "
            "are available for human review."
        )
    if preprocess_result.source_page_count > preprocess_result.page_count:
        notes.append(
            f"Only the first {preprocess_result.page_count} of "
            f"{preprocess_result.source_page_count} pages were processed."
        )

    logger.info(
        "Pipeline completed for %s in %d ms: %s, status=%s, fields=%d",
        filename,
        elapsed_ms,
        classification.document_type.value,
        validation.status.value,
        len(extraction.fields),
    )
    return PipelineResult(
        document_type=classification.document_type,
        classification=classification,
        fields=extraction,
        validation=validation,
        raw_text=ocr.text,
        page_count=preprocess_result.page_count,
        processing_time_ms=elapsed_ms,
        preview_image_path=preview,
        preprocess_result=preprocess_result,
        ocr=ocr,
        notes=notes,
    )
