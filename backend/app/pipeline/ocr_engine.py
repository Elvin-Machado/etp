"""Tesseract OCR wrapper.

Produces word-level text, confidence, pixel bounding boxes, and LayoutLMv3
compatible bounding boxes normalised to the 0-1000 range.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean

import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError
from pytesseract import Output

from app.config import Settings, get_settings
from app.pipeline.preprocess import PageArtifacts

logger = logging.getLogger(__name__)


class OCRError(RuntimeError):
    """Raised when OCR cannot be completed for a page."""


@dataclass(slots=True)
class OCRWord:
    """One recognised word."""

    text: str
    confidence: float
    bbox: list[int]
    normalized_bbox: list[int]
    page: int
    block_num: int
    paragraph_num: int
    line_num: int
    word_num: int

    @property
    def x_center(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2.0

    @property
    def y_center(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2.0


@dataclass(slots=True)
class OCRLine:
    """A logical OCR line built from adjacent words."""

    text: str
    words: list[OCRWord]
    bbox: list[int]
    normalized_bbox: list[int]
    page: int

    @property
    def confidence(self) -> float:
        if not self.words:
            return 0.0
        return round(mean(word.confidence for word in self.words), 4)


@dataclass(slots=True)
class OCRResult:
    """OCR output for a single page."""

    page: int
    width: int
    height: int
    words: list[OCRWord] = field(default_factory=list)
    lines: list[OCRLine] = field(default_factory=list)
    text: str = ""

    @property
    def average_confidence(self) -> float:
        if not self.words:
            return 0.0
        return round(mean(word.confidence for word in self.words), 4)


@dataclass(slots=True)
class DocumentOCR:
    """OCR output for every processed page of a document."""

    pages: list[OCRResult] = field(default_factory=list)

    @property
    def words(self) -> list[OCRWord]:
        return [word for page in self.pages for word in page.words]

    @property
    def lines(self) -> list[OCRLine]:
        return [line for page in self.pages for line in page.lines]

    @property
    def text(self) -> str:
        return "\n".join(page.text for page in self.pages if page.text).strip()

    @property
    def average_confidence(self) -> float:
        words = self.words
        if not words:
            return 0.0
        return round(mean(word.confidence for word in words), 4)


def _configure_tesseract(settings: Settings) -> None:
    if settings.tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd


def _clamp(value: int, lower: int, upper: int) -> int:
    return max(lower, min(upper, value))


def _normalise_bbox(bbox: list[int], width: int, height: int) -> list[int]:
    """Map a pixel bbox to LayoutLM's inclusive 0-1000 coordinate space."""

    if width <= 0 or height <= 0:
        return [0, 0, 0, 0]
    x0, y0, x1, y1 = bbox
    return [
        _clamp(int(round(x0 * 1000.0 / width)), 0, 1000),
        _clamp(int(round(y0 * 1000.0 / height)), 0, 1000),
        _clamp(int(round(x1 * 1000.0 / width)), 0, 1000),
        _clamp(int(round(y1 * 1000.0 / height)), 0, 1000),
    ]


def _load_image(image_path: Path) -> Image.Image:
    try:
        with Image.open(image_path) as opened:
            return ImageOps.exif_transpose(opened).convert("RGB").copy()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise OCRError(f"Unable to open image for OCR: {exc}") from exc


def _safe_int(value: object, default: int = 0) -> int:
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return default


def _group_lines(
    words: list[OCRWord], page: int, width: int, height: int
) -> list[OCRLine]:
    grouped: dict[tuple[int, int, int], list[OCRWord]] = {}
    for word in words:
        key = (word.block_num, word.paragraph_num, word.line_num)
        grouped.setdefault(key, []).append(word)

    lines: list[OCRLine] = []
    for key in sorted(grouped):
        line_words = sorted(grouped[key], key=lambda item: item.bbox[0])
        x0 = min(word.bbox[0] for word in line_words)
        y0 = min(word.bbox[1] for word in line_words)
        x1 = max(word.bbox[2] for word in line_words)
        y1 = max(word.bbox[3] for word in line_words)
        bbox = [x0, y0, x1, y1]
        lines.append(
            OCRLine(
                text=" ".join(word.text for word in line_words).strip(),
                words=line_words,
                bbox=bbox,
                normalized_bbox=_normalise_bbox(bbox, width, height),
                page=page,
            )
        )
    return lines


def extract_page(
    image_path: Path,
    page: int = 1,
    *,
    settings: Settings | None = None,
) -> OCRResult:
    """Run Tesseract on one page image and return structured words and lines."""

    cfg = settings or get_settings()
    _configure_tesseract(cfg)
    image = _load_image(image_path)
    width, height = image.size
    if width <= 0 or height <= 0:
        raise OCRError("Image has invalid dimensions")

    config = f"--oem 3 --psm {cfg.ocr_psm}"
    try:
        data = pytesseract.image_to_data(
            image,
            lang=cfg.ocr_language,
            config=config,
            output_type=Output.DICT,
            timeout=cfg.ocr_timeout_seconds,
        )
    except pytesseract.TesseractNotFoundError as exc:
        raise OCRError(
            "Tesseract binary not found. Install tesseract-ocr and/or set "
            "TESSERACT_CMD."
        ) from exc
    except pytesseract.TesseractError as exc:
        raise OCRError(f"Tesseract failed: {exc}") from exc
    except RuntimeError as exc:
        raise OCRError(f"Tesseract timed out or crashed: {exc}") from exc
    except Exception as exc:  # pragma: no cover - defensive
        raise OCRError(f"Unexpected OCR failure: {exc}") from exc
    finally:
        image.close()

    words: list[OCRWord] = []
    count = len(data.get("text", []))
    for index in range(count):
        text = str(data["text"][index] or "").strip()
        if not text:
            continue
        raw_confidence = float(data["conf"][index])
        if raw_confidence < 0:
            continue
        x = _safe_int(data["left"][index])
        y = _safe_int(data["top"][index])
        w = max(0, _safe_int(data["width"][index]))
        h = max(0, _safe_int(data["height"][index]))
        x0 = _clamp(x, 0, width)
        y0 = _clamp(y, 0, height)
        x1 = _clamp(x + w, 0, width)
        y1 = _clamp(y + h, 0, height)
        if x1 <= x0 or y1 <= y0:
            continue
        bbox = [x0, y0, x1, y1]
        words.append(
            OCRWord(
                text=text,
                confidence=round(min(1.0, max(0.0, raw_confidence / 100.0)), 4),
                bbox=bbox,
                normalized_bbox=_normalise_bbox(bbox, width, height),
                page=page,
                block_num=_safe_int(data["block_num"][index]),
                paragraph_num=_safe_int(data["par_num"][index]),
                line_num=_safe_int(data["line_num"][index]),
                word_num=_safe_int(data["word_num"][index]),
            )
        )

    if not words:
        raise OCRError(f"No readable text found on page {page}")

    lines = _group_lines(words, page=page, width=width, height=height)
    text = "\n".join(line.text for line in lines if line.text).strip()
    logger.debug(
        "OCR page %s: %s words, %s lines, avg confidence %.3f",
        page,
        len(words),
        len(lines),
        mean(word.confidence for word in words),
    )
    return OCRResult(
        page=page,
        width=width,
        height=height,
        words=words,
        lines=lines,
        text=text,
    )


def extract_document(
    pages: list[PageArtifacts],
    *,
    settings: Settings | None = None,
) -> DocumentOCR:
    """OCR every preprocessed page, tolerating blank pages.

    At least one page must contain readable text; otherwise an :class:`OCRError`
    is raised so the document can be marked as failed.
    """

    cfg = settings or get_settings()
    results: list[OCRResult] = []
    errors: list[str] = []
    for artifact in pages:
        try:
            results.append(
                extract_page(
                    artifact.image_path, page=artifact.page_number, settings=cfg
                )
            )
        except OCRError as exc:
            errors.append(str(exc))
            logger.warning(
                "Skipping OCR failure for page %s: %s",
                artifact.page_number,
                exc,
            )

    if not results:
        joined = "; ".join(errors) or "OCR produced no output"
        raise OCRError(f"Document could not be read: {joined}")

    return DocumentOCR(pages=results)
