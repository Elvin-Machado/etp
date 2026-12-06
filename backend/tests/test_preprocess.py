"""Preprocessing tests using synthetic scanned documents."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from app.pipeline.preprocess import (
    PreprocessingError,
    detect_skew_angle,
    preprocess_document,
)


def _draw_invoice(path: Path, size: tuple[int, int] = (1200, 1500)) -> Path:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("/usr/share/fonts/TTF/DejaVuSans.ttf", 32)
    except OSError:
        font = ImageFont.load_default()
    lines = [
        "ACME OFFICE SUPPLIES",
        "Invoice Number: INV-2026-0042",
        "Date: 05/14/2026",
        "Bill To: Northwind Traders",
        "Subtotal: $1,120.00",
        "Tax: $112.00",
        "Total: $1,232.00",
    ]
    for index, text in enumerate(lines):
        draw.text((80, 100 + index * 90), text, fill="black", font=font)
    draw.line((80, 800, 1120, 800), fill="black", width=2)
    image.save(path)
    return path


def test_detect_skew_angle_on_rotated_page(tmp_path: Path) -> None:
    source = _draw_invoice(tmp_path / "page.png")
    with Image.open(source) as opened:
        rotated = opened.convert("RGB").rotate(
            5, expand=True, fillcolor="white", resample=Image.Resampling.BICUBIC
        )
    rotated.save(source)

    gray = cv2.cvtColor(np.array(rotated), cv2.COLOR_RGB2GRAY)
    angle = detect_skew_angle(gray)

    # A counter-clockwise PIL rotation yields a negative detected angle.
    assert angle == pytest.approx(-5.0, abs=1.0)


def test_preprocess_writes_clean_and_binary_pages(tmp_path: Path) -> None:
    source = _draw_invoice(tmp_path / "page.png")
    result = preprocess_document(source, tmp_path / "processed")

    assert result.page_count == 1
    page = result.pages[0]
    assert page.image_path.exists()
    assert page.binary_path.exists()
    assert page.width > 0 and page.height > 0

    clean = cv2.imread(str(page.image_path))
    binary = cv2.imread(str(page.binary_path), cv2.IMREAD_GRAYSCALE)
    assert clean is not None and clean.ndim == 3
    assert binary is not None
    assert set(np.unique(binary)).issubset({0, 255})


def test_corrupt_image_raises_preprocessing_error(tmp_path: Path) -> None:
    corrupt = tmp_path / "broken.png"
    corrupt.write_bytes(b"this is not an image")

    with pytest.raises(PreprocessingError):
        preprocess_document(corrupt, tmp_path / "processed")


def test_missing_and_empty_inputs_raise(tmp_path: Path) -> None:
    with pytest.raises(PreprocessingError):
        preprocess_document(tmp_path / "missing.png", tmp_path / "processed")

    empty = tmp_path / "empty.png"
    empty.touch()
    with pytest.raises(PreprocessingError):
        preprocess_document(empty, tmp_path / "processed")
