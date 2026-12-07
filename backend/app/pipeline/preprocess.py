"""Document image preprocessing.

The pipeline converts PDFs (or images) to RGB page images, removes noise,
deskews the page, and produces a binarised copy for downstream inspection.
All artifacts are written as PNG files under the per-document output folder.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from pdf2image import convert_from_path, pdfinfo_from_path
from pdf2image.exceptions import (
    PDFInfoNotInstalledError,
    PDFPageCountError,
    PDFSyntaxError,
)
from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

#: Hard ceiling on raster dimensions after PDF conversion. Larger pages are
#: downscaled to bound memory and OCR time.
MAX_IMAGE_DIMENSION = 12_000
#: Upper bound on enlargement of small images (beyond this, detail is invented).
MAX_UPSCALE_FACTOR = 4.0


class PreprocessingError(RuntimeError):
    """Raised when a source document cannot be converted to usable images."""


@dataclass(slots=True)
class PageArtifacts:
    """Files and metadata produced for one document page."""

    page_number: int
    image_path: Path
    binary_path: Path
    width: int
    height: int
    skew_angle: float


@dataclass(slots=True)
class PreprocessResult:
    """Result of preprocessing a complete document."""

    pages: list[PageArtifacts] = field(default_factory=list)
    source_kind: str = "image"
    source_page_count: int = 1

    @property
    def page_count(self) -> int:
        return len(self.pages)


def _load_pil_pages(
    input_path: Path,
    *,
    dpi: int,
    max_pages: int,
    poppler_path: str | None,
) -> tuple[list[Image.Image], int]:
    suffix = input_path.suffix.lower()
    if suffix == ".pdf":
        try:
            info = pdfinfo_from_path(str(input_path), poppler_path=poppler_path)
            source_pages = int(info.get("Pages", 0))
        except (PDFInfoNotInstalledError, PDFPageCountError, PDFSyntaxError) as exc:
            raise PreprocessingError(f"Unable to read PDF metadata: {exc}") from exc
        except Exception as exc:  # pragma: no cover - backend specific errors
            raise PreprocessingError(f"Unable to inspect PDF: {exc}") from exc

        if source_pages <= 0:
            raise PreprocessingError("PDF contains no pages")
        last_page = min(source_pages, max_pages)
        try:
            pages = convert_from_path(
                str(input_path),
                dpi=dpi,
                first_page=1,
                last_page=last_page,
                fmt="png",
                poppler_path=poppler_path,
                thread_count=2,
            )
        except (PDFInfoNotInstalledError, PDFPageCountError, PDFSyntaxError) as exc:
            raise PreprocessingError(f"Unable to rasterise PDF: {exc}") from exc
        except Exception as exc:  # pragma: no cover - backend specific errors
            raise PreprocessingError(f"Unable to rasterise PDF: {exc}") from exc
        if not pages:
            raise PreprocessingError("PDF produced no page images")
        return pages, source_pages

    try:
        with Image.open(input_path) as opened:
            opened.seek(0)
            image = ImageOps.exif_transpose(opened).convert("RGB").copy()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ) as exc:
        raise PreprocessingError(f"Unsupported or corrupt image: {exc}") from exc
    return [image], 1


def _pil_to_bgr(image: Image.Image) -> np.ndarray:
    rgb = np.asarray(image.convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _clean_small_noise(image: np.ndarray) -> np.ndarray:
    """Remove isolated salt-and-pepper pixels without eroding strokes."""

    kernel = np.ones((2, 2), np.uint8)
    return cv2.morphologyEx(image, cv2.MORPH_OPEN, kernel, iterations=1)


def detect_skew_angle(gray: np.ndarray, max_angle: float = 15.0) -> float:
    """Estimate document skew in degrees.

    A positive value means text baselines slope downwards to the right
    (clockwise rotation). Hough-line voting is used first; a projection-profile
    search is used for pages with too few straight lines.
    """

    if gray.size == 0:
        return 0.0

    height, width = gray.shape[:2]
    scale = min(1.0, 1200.0 / max(height, width))
    if scale < 1.0:
        resized = cv2.resize(
            gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA
        )
    else:
        resized = gray

    blurred = cv2.GaussianBlur(resized, (3, 3), 0)
    edges = cv2.Canny(blurred, 50, 150, apertureSize=3)
    min_line = max(30, int(resized.shape[1] * 0.20))
    lines = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=np.pi / 180.0,
        threshold=60,
        minLineLength=min_line,
        maxLineGap=20,
    )

    angles: list[float] = []
    weights: list[float] = []
    if lines is not None:
        for line in lines[:, 0, :]:
            x1, y1, x2, y2 = (float(value) for value in line)
            dx, dy = x2 - x1, y2 - y1
            if abs(dx) < 1e-6:
                continue
            angle = float(np.degrees(np.arctan2(dy, dx)))
            if angle > 90.0:
                angle -= 180.0
            elif angle < -90.0:
                angle += 180.0
            if abs(angle) <= max_angle:
                angles.append(angle)
                weights.append(float(np.hypot(dx, dy)))

    if len(angles) >= 3:
        # Weighted median is robust against a handful of non-text lines.
        order = np.argsort(angles)
        sorted_angles = np.asarray(angles, dtype=np.float64)[order]
        sorted_weights = np.asarray(weights, dtype=np.float64)[order]
        cumulative = np.cumsum(sorted_weights)
        median_index = int(np.searchsorted(cumulative, cumulative[-1] / 2.0))
        median_index = min(median_index, len(sorted_angles) - 1)
        estimated = float(sorted_angles[median_index])
        return 0.0 if abs(estimated) < 0.25 else round(estimated, 2)
    return _projection_skew_angle(resized, max_angle=max_angle)


def _projection_skew_angle(gray: np.ndarray, max_angle: float) -> float:
    """Fallback deskew using the sharpness of horizontal projection profiles."""

    scale = min(1.0, 800.0 / max(gray.shape[:2]))
    small = (
        gray
        if scale >= 1.0
        else cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    )
    binary = cv2.adaptiveThreshold(
        small,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV,
        31,
        15,
    )
    height, width = binary.shape[:2]
    center = (width / 2.0, height / 2.0)
    best_angle = 0.0
    best_score = -1.0
    candidates = np.arange(-max_angle, max_angle + 0.01, 0.5)
    for angle in candidates:
        matrix = cv2.getRotationMatrix2D(center, float(angle), 1.0)
        rotated = cv2.warpAffine(
            binary,
            matrix,
            (width, height),
            flags=cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        row_sums = rotated.sum(axis=1, dtype=np.float64)
        score = float(np.var(np.diff(row_sums)))
        if score > best_score:
            best_score = score
            best_angle = float(angle)
    return 0.0 if abs(best_angle) < 0.25 else round(best_angle, 2)


def _rotation_matrix(
    shape: tuple[int, ...], angle: float
) -> tuple[np.ndarray, int, int]:
    """Build an affine matrix that rotates without clipping page corners."""

    height, width = shape[:2]
    center = (width / 2.0, height / 2.0)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    cos = abs(matrix[0, 0])
    sin = abs(matrix[0, 1])
    new_width = int(np.ceil((height * sin) + (width * cos)))
    new_height = int(np.ceil((height * cos) + (width * sin)))
    matrix[0, 2] += (new_width / 2.0) - center[0]
    matrix[1, 2] += (new_height / 2.0) - center[1]
    return matrix, new_width, new_height


def deskew(image: np.ndarray, angle: float) -> np.ndarray:
    """Rotate a BGR or grayscale image by ``angle`` degrees."""

    if abs(angle) < 0.01:
        return image
    matrix, new_width, new_height = _rotation_matrix(image.shape, angle)
    border = (255, 255, 255) if image.ndim == 3 else 255
    return cv2.warpAffine(
        image,
        matrix,
        (new_width, new_height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border,
    )


def enhance_contrast(gray: np.ndarray) -> np.ndarray:
    """Apply CLAHE local contrast enhancement to a grayscale page."""

    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return clahe.apply(gray)


def binarise(gray: np.ndarray) -> np.ndarray:
    """Adaptive binarisation tuned for scanned documents."""

    height, width = gray.shape[:2]
    block = max(15, (min(height, width) // 40) | 1)
    block = min(block, 51)
    binary = cv2.adaptiveThreshold(
        gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        block,
        15,
    )
    return _clean_small_noise(binary)


def _process_page(
    image: Image.Image,
    page_number: int,
    output_dir: Path,
    settings: Settings,
) -> PageArtifacts:
    bgr = _pil_to_bgr(image)
    if bgr.size == 0 or bgr.shape[0] < 20 or bgr.shape[1] < 20:
        raise PreprocessingError(f"Page {page_number} is too small to process")

    longest_side = max(bgr.shape[:2])
    if longest_side > MAX_IMAGE_DIMENSION:
        scale = MAX_IMAGE_DIMENSION / float(longest_side)
        bgr = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        logger.warning(
            "Page %s downscaled from %d px to %d px",
            page_number,
            longest_side,
            MAX_IMAGE_DIMENSION,
        )

    # Small images (web thumbnails, screenshots, low-resolution scans) have
    # text only a few pixels tall, which Tesseract cannot read. Enlarge them
    # so typical body text reaches a readable height.
    if longest_side < settings.min_image_dimension:
        scale = min(
            MAX_UPSCALE_FACTOR, settings.min_image_dimension / float(longest_side)
        )
        bgr = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        logger.info(
            "Page %s upscaled x%.2f from %d px for OCR",
            page_number,
            scale,
            longest_side,
        )

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    denoised = cv2.bilateralFilter(gray, d=9, sigmaColor=75, sigmaSpace=75)
    angle = detect_skew_angle(denoised, max_angle=settings.deskew_max_angle)
    if abs(angle) >= 0.25:
        gray = deskew(gray, angle)
        denoised = deskew(denoised, angle)
        logger.debug("Page %s deskewed by %.2f degrees", page_number, angle)
    else:
        angle = 0.0

    # The clean page is what OCR and LayoutLMv3 consume (and what reviewers
    # see): deskewed grayscale with local contrast enhancement. CLAHE lifts
    # faded print and uneven phone-camera lighting without the stroke damage
    # that hard binarisation causes on photos.
    clean = enhance_contrast(gray)
    binary = binarise(denoised)

    image_path = output_dir / f"page_{page_number:03d}.png"
    binary_path = output_dir / f"page_{page_number:03d}_binary.png"
    if not cv2.imwrite(str(image_path), clean, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise PreprocessingError(f"Could not write clean image for page {page_number}")
    if not cv2.imwrite(str(binary_path), binary, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise PreprocessingError(
            f"Could not write binarised image for page {page_number}"
        )

    height, width = clean.shape[:2]
    return PageArtifacts(
        page_number=page_number,
        image_path=image_path,
        binary_path=binary_path,
        width=width,
        height=height,
        skew_angle=angle,
    )


def preprocess_document(
    input_path: Path,
    output_dir: Path,
    *,
    settings: Settings | None = None,
) -> PreprocessResult:
    """Run the complete preprocessing stage for a PDF or image."""

    cfg = settings or get_settings()
    input_path = Path(input_path)
    if not input_path.exists() or not input_path.is_file():
        raise PreprocessingError(f"Input file does not exist: {input_path}")
    if input_path.stat().st_size == 0:
        raise PreprocessingError("Input file is empty")

    output_dir.mkdir(parents=True, exist_ok=True)
    for old_page in output_dir.glob("page_*.png"):
        old_page.unlink(missing_ok=True)

    pages, source_page_count = _load_pil_pages(
        input_path,
        dpi=cfg.pdf_dpi,
        max_pages=cfg.max_pdf_pages,
        poppler_path=cfg.poppler_path,
    )
    artifacts: list[PageArtifacts] = []
    for index, page in enumerate(pages, start=1):
        try:
            artifacts.append(_process_page(page, index, output_dir, cfg))
        except PreprocessingError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            raise PreprocessingError(
                f"Failed to preprocess page {index}: {exc}"
            ) from exc
        finally:
            page.close()

    logger.info(
        "Preprocessed %s page(s) from %s into %s",
        len(artifacts),
        input_path.name,
        output_dir,
    )
    return PreprocessResult(
        pages=artifacts,
        source_kind="pdf" if input_path.suffix.lower() == ".pdf" else "image",
        source_page_count=source_page_count,
    )
