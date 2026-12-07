"""Generate a labelled synthetic dataset for LayoutLMv3 fine-tuning.

Public datasets do not contain the fields this system extracts (FUNSD only has
generic question/answer/header tags), so this script renders realistic
invoices, receipts, application forms, and identity cards with known field
values and turns them into BIO-tagged training records.

Crucially, every rendered page goes through the *same* preprocessing and
Tesseract OCR as production (``app.pipeline.preprocess`` and
``app.pipeline.ocr_engine``). Labels are attached to the resulting OCR words,
so the model learns from exactly the tokens, boxes, and page images it will
see at inference time, including OCR mistakes and phone-photo degradation.

Usage (from ``backend/``)::

    python training/generate_synthetic.py --out data/synthetic --count 1500

Output: ``<out>/dataset.jsonl`` plus ``<out>/images/*.png``. Each record has
``words``, ``bboxes`` (0-1000), ``labels`` (BIO strings), ``image``,
``doc_type``, and the ground-truth ``fields`` used for end-to-end evaluation.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import random
import re
import shutil
import sys
import tempfile
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

LOGGER = logging.getLogger("generate_synthetic")

# --------------------------------------------------------------------------
# Fonts
# --------------------------------------------------------------------------

_FONT_CANDIDATES: tuple[str, ...] = (
    "DejaVuSans.ttf",
    "DejaVuSans-Bold.ttf",
    "DejaVuSerif.ttf",
    "DejaVuSerif-Bold.ttf",
    "DejaVuSansMono.ttf",
    "LiberationSans-Regular.ttf",
    "LiberationSans-Bold.ttf",
    "LiberationSerif-Regular.ttf",
    "LiberationSerif-Bold.ttf",
    "LiberationMono-Regular.ttf",
    "NotoSans-Regular.ttf",
    "NotoSans-Bold.ttf",
    "NotoSerif-Regular.ttf",
    "NotoSerif-Bold.ttf",
    "NotoSansMono-Regular.ttf",
    "FiraSans-Book.ttf",
    "FiraSans-Bold.ttf",
    "Vera.ttf",
    "VeraSe.ttf",
    "AdwaitaSans-Regular.ttf",
    # Windows / macOS equivalents
    "arial.ttf",
    "arialbd.ttf",
    "times.ttf",
    "cour.ttf",
    "calibri.ttf",
    "verdana.ttf",
    "Arial.ttf",
    "Georgia.ttf",
)
_FONT_DIRS: tuple[Path, ...] = (
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path.home() / ".local/share/fonts",
    Path("C:/Windows/Fonts"),
    Path("/Library/Fonts"),
    Path("/System/Library/Fonts/Supplemental"),
)
#: Fonts known to contain the Indian rupee sign.
_RUPEE_FONTS = ("DejaVu", "Noto", "Liberation")


def discover_fonts(extra_dir: Path | None = None) -> list[Path]:
    wanted = {name.lower() for name in _FONT_CANDIDATES}
    found: dict[str, Path] = {}
    dirs = ([extra_dir] if extra_dir else []) + list(_FONT_DIRS)
    for directory in dirs:
        if not directory.is_dir():
            continue
        for path in directory.rglob("*"):
            key = path.name.lower()
            if key in wanted and key not in found:
                found[key] = path
    return sorted(found.values())


# --------------------------------------------------------------------------
# Content generators
# --------------------------------------------------------------------------

_FIRST = ["Rahul", "Priya", "Arjun", "Ananya", "Vikram", "Sneha", "Karthik", "Divya", "Rohan", "Kavya", "Aditya", "Meera", "Suresh", "Lakshmi", "Elvin", "Fatima", "Imran", "Joseph", "Mary", "Thomas", "Anil", "Deepa", "Ravi", "Pooja", "Nikhil", "Shreya", "James", "Emma", "Oliver", "Sophia", "Liam", "Olivia", "Noah", "Ava", "Daniel", "Grace", "Michael", "Sarah", "David", "Hannah", "Arun", "Nisha", "Manoj", "Rekha", "Sanjay"]
_LAST = ["Sharma", "Patel", "Reddy", "Nair", "Iyer", "Rao", "Gupta", "Kumar", "Singh", "Menon", "Pillai", "Das", "Machado", "DSouza", "Fernandes", "Khan", "Shetty", "Hegde", "Kulkarni", "Joshi", "Bhat", "Smith", "Johnson", "Brown", "Taylor", "Wilson", "Martin", "Clarke", "Walker", "Hughes", "Evans", "Mehta"]
_BIZ_PREFIX = ["Sri Lakshmi", "Vebstar", "Acme", "Global", "Sunrise", "Metro", "Royal", "Prime", "Bharat", "Classic", "Green Leaf", "Blue Star", "Silver Line", "Golden", "Apex", "National", "City", "Coastal", "Sai", "Ganesh", "Om Sai", "New India", "Pioneer", "Bright", "Unity", "Everest", "Lotus", "Delta", "Orion"]
_BIZ_TRADE = ["Electricals", "Electrical Accessories", "Traders", "Hardware", "Supplies", "Enterprises", "Stores", "Pharma", "Textiles", "Furniture", "Stationers", "Agencies", "Motors", "Electronics", "Paints", "Plywood", "Foods", "Distributors", "Services", "Industries", "Mart", "Cafe", "Bakery", "Restaurant", "Medicals", "Opticals", "Book House", "Sanitary Ware"]
_BIZ_SUFFIX = ("", "", "", "Pvt. Ltd.", "Ltd.", "LLP", "& Co.", "& Sons", "Inc.")
_CITIES = ["Bengaluru", "Mangaluru", "Mysuru", "Udupi", "Chennai", "Mumbai", "Pune", "Hyderabad", "Kochi", "Goa", "Delhi", "Kolkata", "London", "Manchester", "Boston", "Austin"]
_STREETS = ["MG Road", "Station Road", "Main Road", "Market Street", "1st Cross", "Church Street", "Industrial Area", "High Street", "Brigade Road", "Car Street", "Park Avenue"]
_ITEMS = ["Neon Rope Light", "LED Bulb 9W", "Copper Wire 1.5mm", "Switch Board", "MCB 32A", "Ceiling Fan", "PVC Pipe 1in", "Wall Paint 4L", "Plywood Sheet", "Door Handle", "A4 Paper Ream", "Printer Toner", "Office Chair", "Masala Dosa", "Filter Coffee", "Veg Biryani", "Cold Drink", "Paneer Tikka", "Notebook", "Ball Pen Box", "Extension Cord", "Tube Light", "Socket 6A", "Cable Tie Pack", "Consulting Hours", "Repair Service", "Cotton Shirt", "Rice 5kg", "Sugar 1kg", "Cooking Oil 1L", "Shampoo", "Soap Pack"]


def person_name(rng: random.Random) -> str:
    name = f"{rng.choice(_FIRST)} {rng.choice(_LAST)}"
    if rng.random() < 0.15:
        name = f"{rng.choice(_FIRST)} {rng.choice('ABCDEKMNRS')}. {rng.choice(_LAST)}"
    return name.upper() if rng.random() < 0.3 else name


def business_name(rng: random.Random) -> str:
    parts = [rng.choice(_BIZ_PREFIX), rng.choice(_BIZ_TRADE), rng.choice(_BIZ_SUFFIX)]
    name = " ".join(part for part in parts if part)
    return name.upper() if rng.random() < 0.35 else name


def address(rng: random.Random) -> str:
    return f"#{rng.randint(1, 999)}, {rng.choice(_STREETS)}, {rng.choice(_CITIES)}"


def phone(rng: random.Random) -> str:
    return rng.choice(
        [
            f"+91 {rng.randint(70000, 99999)} {rng.randint(10000, 99999)}",
            f"0{rng.randint(80, 99)}-{rng.randint(2000000, 9999999)}",
            f"{rng.randint(7000000000, 9999999999)}",
        ]
    )


def random_date(
    rng: random.Random, start_year: int = 2016, end_year: int = 2026
) -> date:
    start = date(start_year, 1, 1)
    span = (date(end_year, 12, 28) - start).days
    return start + timedelta(days=rng.randint(0, span))


_DATE_FORMATS = (
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%Y-%m-%d",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d-%b-%Y",
)


def format_date(rng: random.Random, value: date) -> str:
    return value.strftime(rng.choice(_DATE_FORMATS))


def indian_grouping(value: float) -> str:
    whole, frac = f"{value:.2f}".split(".")
    if len(whole) <= 3:
        return f"{whole}.{frac}"
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + f",{tail}.{frac}"


def money_formatter(rng: random.Random, rupee_ok: bool):
    styles = ["plain", "comma", "rs", "rs_dot", "inr", "dollar"]
    if rupee_ok:
        styles += ["rupee", "rupee"]
    style = rng.choice(styles)
    indian = rng.random() < 0.5

    def fmt(value: float) -> str:
        grouped = indian_grouping(value) if indian else f"{value:,.2f}"
        return {
            "plain": f"{value:.2f}",
            "comma": grouped,
            "rs": f"Rs {grouped}",
            "rs_dot": f"Rs. {grouped}",
            "inr": f"INR {grouped}",
            "dollar": f"${value:,.2f}",
            "rupee": f"₹{grouped}",
        }[style]

    return fmt


def invoice_number(rng: random.Random) -> str:
    year = rng.randint(18, 26)
    return rng.choice(
        [
            f"INV-{2000 + year}-{rng.randint(1, 9999):04d}",
            f"GST/{year}-{year + 1}/{rng.randint(1, 999)}",
            f"{rng.randint(100, 99999)}",
            f"{rng.choice('ABCDKMS')}-{rng.randint(100, 99999):05d}",
            f"BILL/{rng.randint(1, 9999):04d}",
            f"INV{rng.randint(10000, 999999)}",
            f"{rng.choice(['SI', 'TI', 'RC'])}{rng.randint(1000, 99999)}",
        ]
    )


def id_number(rng: random.Random, kind: str) -> str:
    letters = "ABCDEFGHJKLMNPRSTUVWXYZ"
    if kind == "passport":
        return f"{rng.choice(letters)}{rng.randint(1000000, 9999999)}"
    if kind == "pan":
        return (
            "".join(rng.choice(letters) for _ in range(5))
            + f"{rng.randint(1000, 9999)}{rng.choice(letters)}"
        )
    if kind == "dl":
        return f"KA{rng.randint(1, 70):02d}{rng.randint(2005, 2024)}{rng.randint(1000000, 9999999)}"
    if kind == "voter":
        return (
            "".join(rng.choice(letters) for _ in range(3))
            + f"{rng.randint(1000000, 9999999)}"
        )
    return f"{rng.choice(['APP', 'REG', 'EMP', 'MEM'])}-{rng.randint(10000, 999999)}"


# --------------------------------------------------------------------------
# Rendering primitives
# --------------------------------------------------------------------------


def _is_bold(path: Path) -> bool:
    return "Bold" in path.name or path.stem.lower().endswith("bd")


@dataclass
class FieldSpan:
    name: str
    value: str
    bbox: tuple[int, int, int, int]


@dataclass
class Canvas:
    image: Image.Image
    draw: ImageDraw.ImageDraw
    fonts: list[Path]
    rng: random.Random
    spans: list[FieldSpan] = field(default_factory=list)
    truth: dict[str, str] = field(default_factory=dict)
    body_path: Path | None = None

    @classmethod
    def new(
        cls, size: tuple[int, int], fonts: list[Path], rng: random.Random
    ) -> Canvas:
        tone = rng.randint(238, 255)
        tint = (tone, tone - rng.randint(0, 6), tone - rng.randint(0, 14))
        image = Image.new("RGB", size, tint)
        regular = [p for p in fonts if not _is_bold(p)]
        body = rng.choice(regular or fonts) if fonts else None
        return cls(
            image=image,
            draw=ImageDraw.Draw(image),
            fonts=fonts,
            rng=rng,
            body_path=body,
        )

    @property
    def rupee_ok(self) -> bool:
        return self.body_path is not None and any(
            key in self.body_path.name for key in _RUPEE_FONTS
        )

    def font(
        self, size: int, *, bold: bool = False, path: Path | None = None
    ) -> ImageFont.FreeTypeFont:
        if path is None and not bold:
            path = self.body_path
        if path is None:
            choices = [p for p in self.fonts if _is_bold(p)]
            path = self.rng.choice(choices or self.fonts) if self.fonts else None
        if path is None:
            return ImageFont.load_default(size)
        return ImageFont.truetype(str(path), size)

    def text(
        self,
        xy: tuple[int, int],
        text: str,
        font: ImageFont.FreeTypeFont,
        *,
        field_name: str | None = None,
        anchor: str = "la",
        fill: tuple[int, int, int] | None = None,
    ) -> tuple[int, int, int, int]:
        colour = fill or (self.rng.randint(0, 50),) * 3
        self.draw.text(xy, text, font=font, fill=colour, anchor=anchor)
        bbox = self.draw.textbbox(xy, text, font=font, anchor=anchor)
        if field_name:
            self.spans.append(FieldSpan(field_name, text, bbox))
            self.truth[field_name] = text
        return bbox

    def labelled(
        self,
        xy: tuple[int, int],
        label: str,
        value: str,
        font: ImageFont.FreeTypeFont,
        *,
        field_name: str | None,
        below: bool = False,
        gap: int = 14,
        value_font: ImageFont.FreeTypeFont | None = None,
    ) -> tuple[int, int, int, int]:
        """Draw ``label`` then ``value`` either to the right or underneath."""

        label_box = self.text(xy, label, font)
        vfont = value_font or font
        if below:
            value_xy = (xy[0], label_box[3] + 8)
        else:
            value_xy = (label_box[2] + gap, xy[1])
        value_box = self.text(value_xy, value, vfont, field_name=field_name)
        return (
            min(label_box[0], value_box[0]),
            min(label_box[1], value_box[1]),
            max(label_box[2], value_box[2]),
            max(label_box[3], value_box[3]),
        )

    def hline(self, y: int, x0: int, x1: int) -> None:
        shade = self.rng.randint(60, 160)
        self.draw.line([(x0, y), (x1, y)], fill=(shade, shade, shade), width=2)


def _amount_block(
    canvas: Canvas,
    *,
    x_label: int,
    x_value: int,
    y: int,
    font: ImageFont.FreeTypeFont,
    rows: Sequence[tuple[str, str, str | None]],
) -> int:
    for label, value, field_name in rows:
        canvas.text((x_label, y), label, font)
        canvas.text((x_value, y), value, font, field_name=field_name, anchor="ra")
        y += int(font.size * 1.7)
    return y


# --------------------------------------------------------------------------
# Document templates
# --------------------------------------------------------------------------


def _line_items(rng: random.Random, count: int) -> list[tuple[str, int, float]]:
    items = []
    for _ in range(count):
        qty = rng.choice([1, 1, 1, 2, 3, 4, 5, 10, 12, 20])
        rate = rng.choice(
            [rng.randint(5, 99), rng.randint(100, 2500), rng.randint(10, 400) + 0.5]
        )
        items.append((rng.choice(_ITEMS), qty, float(rate)))
    return items


def render_invoice(canvas: Canvas) -> None:
    rng = canvas.rng
    width, _ = canvas.image.size
    margin = rng.randint(70, 140)
    body = canvas.font(rng.randint(24, 32))
    small = canvas.font(max(18, body.size - 6))
    head = canvas.font(rng.randint(46, 64), bold=True)
    fmt = money_formatter(rng, canvas.rupee_ok)
    y = margin

    vendor = business_name(rng)
    title = rng.choice(["TAX INVOICE", "INVOICE", "Invoice", "BILL", "GST INVOICE"])
    if rng.random() < 0.5:
        canvas.text((margin, y), vendor, head, field_name="vendor_name")
        canvas.text(
            (width - margin, y + 8),
            title,
            canvas.font(body.size + 10, bold=True),
            anchor="ra",
        )
    else:
        canvas.text(
            (width // 2, y), vendor, head, field_name="vendor_name", anchor="ma"
        )
        y += int(head.size * 1.4)
        canvas.text(
            (width // 2, y), title, canvas.font(body.size + 8, bold=True), anchor="ma"
        )
    y += int(head.size * 1.5)
    canvas.text((margin, y), address(rng), small)
    y += int(small.size * 1.6)
    canvas.text(
        (margin, y),
        f"Ph: {phone(rng)}   GSTIN: 29{''.join(rng.choice('ABCDEFGHKLMNP0123456789') for _ in range(13))}",
        small,
    )
    y += int(small.size * 2.2)
    canvas.hline(y, margin, width - margin)
    y += 24

    inv_label = rng.choice(
        [
            "Invoice No:",
            "Invoice #",
            "Invoice Number:",
            "Bill No.",
            "Inv. No:",
            "Invoice No.",
        ]
    )
    date_label = rng.choice(
        ["Date:", "Invoice Date:", "Dated:", "Bill Date:", "Date of Issue:"]
    )
    inv = invoice_number(rng)
    issued = random_date(rng)
    right_x = width // 2 + rng.randint(40, 140)
    canvas.labelled((right_x, y), inv_label, inv, body, field_name="invoice_number")
    canvas.labelled(
        (right_x, y + int(body.size * 1.8)),
        date_label,
        format_date(rng, issued),
        body,
        field_name="date",
    )
    if rng.random() < 0.6:
        due = issued + timedelta(days=rng.choice([7, 15, 30, 45]))
        canvas.labelled(
            (right_x, y + int(body.size * 3.6)),
            "Due Date:",
            format_date(rng, due),
            body,
            field_name=None,
        )

    customer_label = rng.choice(
        ["Bill To:", "Billed To:", "To,", "Customer:", "Sold To:", "M/s."]
    )
    customer = rng.choice([person_name(rng), business_name(rng)])
    below = rng.random() < 0.5
    canvas.labelled(
        (margin, y),
        customer_label,
        customer,
        body,
        field_name="customer_name",
        below=below,
    )
    y_addr = y + int(body.size * (3.2 if below else 1.8))
    canvas.text((margin, y_addr), address(rng), small)
    y = y_addr + int(small.size * 2.4) + int(body.size * 1.6)
    if rng.random() < 0.4:
        canvas.labelled(
            (margin, y),
            "PO No:",
            f"PO-{rng.randint(1000, 99999)}",
            small,
            field_name=None,
        )
        y += int(small.size * 2)

    # Items table
    canvas.hline(y, margin, width - margin)
    y += 12
    cols = [margin, int(width * 0.55), int(width * 0.68), width - margin]
    for x, heading, anchor in zip(
        cols, ["Description", "Qty", "Rate", "Amount"], ["la", "la", "la", "ra"]
    ):
        canvas.text((x, y), heading, canvas.font(body.size, bold=True), anchor=anchor)
    y += int(body.size * 1.6)
    canvas.hline(y, margin, width - margin)
    y += 14
    subtotal = 0.0
    for name, qty, rate in _line_items(rng, rng.randint(1, 7)):
        amount = qty * rate
        subtotal += amount
        canvas.text((cols[0], y), name, body)
        canvas.text((cols[1], y), str(qty), body)
        canvas.text((cols[2], y), f"{rate:.2f}", body)
        canvas.text((cols[3], y), fmt(amount), body, anchor="ra")
        y += int(body.size * 1.6)
    canvas.hline(y, margin, width - margin)
    y += 20

    rate_pct = rng.choice([0, 5, 12, 18, 18, 28, 20, 10])
    tax = round(subtotal * rate_pct / 100.0, 2)
    total = round(subtotal + tax, 2)
    rows: list[tuple[str, str, str | None]] = [
        (
            rng.choice(["Subtotal", "Sub Total:", "Net Amount", "Taxable Value"]),
            fmt(subtotal),
            "subtotal",
        )
    ]
    tax_style = rng.random()
    if tax_style < 0.35 and rate_pct:
        half = round(tax / 2, 2)
        rows += [
            (f"CGST @ {rate_pct / 2:g}%", fmt(half), None),
            (f"SGST @ {rate_pct / 2:g}%", fmt(half), None),
            ("Total Tax", fmt(tax), "tax_amount"),
        ]
    else:
        tax_label = rng.choice(["Tax", "GST", "VAT", "Sales Tax", "Tax Amount"])
        if rate_pct and rng.random() < 0.6:
            tax_label = f"{tax_label} {rate_pct}%"
        rows.append((tax_label, fmt(tax), "tax_amount"))
    if rng.random() < 0.2:
        rows.append(("Round Off", "0.00", None))
    rows.append(
        (
            rng.choice(
                [
                    "Total",
                    "Grand Total",
                    "Total Amount",
                    "Amount Due",
                    "TOTAL",
                    "Balance Due",
                ]
            ),
            fmt(total),
            "total_amount",
        )
    )
    label_x = int(width * rng.uniform(0.5, 0.62))
    y = _amount_block(
        canvas, x_label=label_x, x_value=width - margin, y=y, font=body, rows=rows
    )

    y += 30
    if rng.random() < 0.6:
        canvas.text(
            (margin, y),
            rng.choice(
                [
                    "Thank you for your business!",
                    "Terms: Payment due within 30 days.",
                    "E. & O.E.",
                    "Goods once sold will not be taken back.",
                ]
            ),
            small,
        )
    if rng.random() < 0.5:
        canvas.text(
            (width - margin, y + 90), "Authorised Signatory", small, anchor="ra"
        )


def render_receipt(canvas: Canvas) -> None:
    rng = canvas.rng
    width, _ = canvas.image.size
    margin = rng.randint(40, 80)
    mono = [p for p in canvas.fonts if "Mono" in p.name or "cour" in p.name.lower()]
    path = rng.choice(mono) if mono and rng.random() < 0.6 else None
    body = canvas.font(rng.randint(24, 30), path=path)
    head = canvas.font(rng.randint(38, 52), bold=True)
    fmt = money_formatter(
        rng,
        any(k in path.name for k in _RUPEE_FONTS) if path else canvas.rupee_ok,
    )
    center = width // 2
    y = margin

    canvas.text(
        (center, y), business_name(rng), head, field_name="vendor_name", anchor="ma"
    )
    y += int(head.size * 1.5)
    canvas.text((center, y), address(rng), body, anchor="ma")
    y += int(body.size * 1.5)
    canvas.text((center, y), f"Tel: {phone(rng)}", body, anchor="ma")
    y += int(body.size * 2)
    canvas.text(
        (center, y),
        rng.choice(
            ["CASH RECEIPT", "SALES RECEIPT", "RECEIPT", "Retail Invoice", "Cash Bill"]
        ),
        canvas.font(body.size + 4, bold=True),
        anchor="ma",
    )
    y += int(body.size * 2)

    issued = random_date(rng)
    date_text = format_date(rng, issued)
    time_text = f"{rng.randint(8, 22):02d}:{rng.randint(0, 59):02d}"
    if rng.random() < 0.5:
        canvas.labelled((margin, y), "Date:", date_text, body, field_name="date")
        canvas.text((width - margin, y), f"Time: {time_text}", body, anchor="ra")
    else:
        canvas.labelled(
            (margin, y),
            rng.choice(["Date:", "Dt:"]),
            date_text,
            body,
            field_name="date",
        )
        y += int(body.size * 1.5)
        canvas.text(
            (margin, y),
            f"Bill No: {rng.randint(100, 99999)}   Cashier: {rng.choice(_FIRST)}",
            body,
        )
    y += int(body.size * 1.8)
    canvas.text((margin, y), "-" * 40, body)
    y += int(body.size * 1.4)

    subtotal = 0.0
    for name, qty, rate in _line_items(rng, rng.randint(1, 8)):
        amount = qty * rate
        subtotal += amount
        canvas.text((margin, y), f"{name[:20]} x{qty}", body)
        canvas.text((width - margin, y), fmt(amount), body, anchor="ra")
        y += int(body.size * 1.45)
    canvas.text((margin, y), "-" * 40, body)
    y += int(body.size * 1.4)

    rate_pct = rng.choice([5, 5, 12, 18, 8, 10])
    tax = round(subtotal * rate_pct / 100.0, 2)
    total = round(subtotal + tax, 2)
    rows = [
        (rng.choice(["Subtotal", "Sub Total", "Net Total"]), fmt(subtotal), "subtotal"),
        (
            rng.choice([f"GST {rate_pct}%", "Tax", f"VAT {rate_pct}%", "Sales Tax"]),
            fmt(tax),
            "tax_amount",
        ),
        (
            rng.choice(["TOTAL", "Total", "Grand Total", "Net Payable"]),
            fmt(total),
            "total_amount",
        ),
    ]
    y = _amount_block(
        canvas, x_label=margin, x_value=width - margin, y=y, font=body, rows=rows
    )
    if rng.random() < 0.5:
        paid = math.ceil(total / 100.0) * 100
        y = _amount_block(
            canvas,
            x_label=margin,
            x_value=width - margin,
            y=y,
            font=body,
            rows=[("Cash", fmt(paid), None), ("Change Due", fmt(paid - total), None)],
        )
    y += 20
    canvas.text(
        (center, y),
        rng.choice(
            [
                "Thank you for your purchase!",
                "Thank you, visit again",
                "Have a nice day",
            ]
        ),
        body,
        anchor="ma",
    )


def render_application_form(canvas: Canvas) -> None:
    rng = canvas.rng
    width, _ = canvas.image.size
    margin = rng.randint(80, 140)
    body = canvas.font(rng.randint(24, 30))
    head = canvas.font(rng.randint(36, 48), bold=True)
    y = margin
    org = (
        business_name(rng)
        if rng.random() < 0.5
        else f"{rng.choice(_CITIES)} {rng.choice(['Co-operative Bank', 'Club', 'University', 'Municipal Office', 'Housing Society'])}"
    )
    canvas.text((width // 2, y), org, head, anchor="ma")
    y += int(head.size * 1.5)
    canvas.text(
        (width // 2, y),
        rng.choice(
            [
                "APPLICATION FORM",
                "Membership Application Form",
                "Loan Application Form",
                "Job Application Form",
                "Admission Application",
            ]
        ),
        canvas.font(body.size + 8, bold=True),
        anchor="ma",
    )
    y += int(body.size * 2.5)
    canvas.text(
        (margin, y),
        rng.choice(
            [
                "Please complete in BLOCK LETTERS.",
                "Please fill all fields.",
                "Please print clearly.",
            ]
        ),
        body,
    )
    y += int(body.size * 2.2)

    entries: list[tuple[str, str, str | None]] = [
        (
            rng.choice(
                ["Application No:", "Application ID:", "Form No:", "Registration No:"]
            ),
            id_number(rng, "app"),
            "id_number",
        ),
        (
            rng.choice(
                ["Applicant Name:", "Full Name:", "Name of Applicant:", "Name:"]
            ),
            person_name(rng),
            "customer_name",
        ),
        ("Date of Birth:", format_date(rng, random_date(rng, 1960, 2005)), None),
        ("Address:", address(rng), None),
        ("Phone:", phone(rng), None),
        (
            "Email:",
            f"{rng.choice(_FIRST).lower()}.{rng.choice(_LAST).lower()}@example.com",
            None,
        ),
        (
            rng.choice(
                ["Occupation:", "Position Applied For:", "Course:", "Membership Type:"]
            ),
            rng.choice(
                [
                    "Engineer",
                    "Teacher",
                    "Business",
                    "Student",
                    "Accountant",
                    "Annual",
                    "B.Com",
                ]
            ),
            None,
        ),
        (
            rng.choice(
                [
                    "Date of Application:",
                    "Application Date:",
                    "Date:",
                    "Date Submitted:",
                ]
            ),
            format_date(rng, random_date(rng)),
            "date",
        ),
    ]
    first, rest = entries[:2], entries[2:]
    rng.shuffle(rest)
    below = rng.random() < 0.3
    for label, value, name in first + rest:
        canvas.labelled(
            (margin, y),
            label,
            value,
            body,
            field_name=name,
            below=below,
            gap=rng.randint(14, 60),
        )
        y += int(body.size * (3.6 if below else 2.2))
        if rng.random() < 0.5:
            canvas.hline(y - int(body.size * 0.5), margin, width - margin)
    y += 30
    canvas.text(
        (margin, y),
        "Declaration: I hereby declare that the above information is true.",
        canvas.font(max(18, body.size - 4)),
    )
    y += 110
    canvas.text((margin, y), "Signature of Applicant", body)
    canvas.text((width - margin, y), "For Office Use Only", body, anchor="ra")


def render_id_card(canvas: Canvas) -> None:
    rng = canvas.rng
    width, height = canvas.image.size
    margin = rng.randint(50, 90)
    body = canvas.font(rng.randint(26, 34))
    head = canvas.font(rng.randint(36, 48), bold=True)
    kind, title = rng.choice(
        [
            ("passport", "REPUBLIC OF INDIA  PASSPORT"),
            ("dl", "DRIVING LICENCE"),
            ("pan", "INCOME TAX DEPARTMENT  PERMANENT ACCOUNT NUMBER CARD"),
            ("voter", "ELECTION COMMISSION OF INDIA  IDENTITY CARD"),
            ("app", "EMPLOYEE IDENTITY CARD"),
        ]
    )
    y = margin
    canvas.text(
        (width // 2, y),
        title,
        head if len(title) < 30 else canvas.font(body.size + 4, bold=True),
        anchor="ma",
    )
    y += int(head.size * 2)
    # Photo placeholder
    photo = (margin, y, margin + int(width * 0.22), y + int(width * 0.28))
    canvas.draw.rectangle(photo, outline=(90, 90, 90), width=3, fill=(205, 205, 210))
    x = photo[2] + 50
    id_label = {
        "passport": "Passport No:",
        "dl": "DL No:",
        "pan": "PAN:",
        "voter": "EPIC No:",
        "app": "ID No:",
    }[kind]
    entries: list[tuple[str, str, str | None]] = [
        ("Name:", person_name(rng).upper(), "customer_name"),
        (
            rng.choice(["Father's Name:", "S/O:", "Nationality:"]),
            person_name(rng).upper() if kind != "passport" else "INDIAN",
            None,
        ),
        (
            rng.choice(["Date of Birth:", "DOB:"]),
            format_date(rng, random_date(rng, 1955, 2006)),
            "date",
        ),
        (id_label, id_number(rng, kind), "id_number"),
    ]
    if kind in {"passport", "dl"}:
        issued = random_date(rng, 2012, 2024)
        entries += [
            ("Date of Issue:", format_date(rng, issued), None),
            ("Date of Expiry:", format_date(rng, issued + timedelta(days=3650)), None),
        ]
    if rng.random() < 0.3:
        entries[0], entries[3] = entries[3], entries[0]
    for label, value, name in entries:
        canvas.labelled(
            (x, y), label, value, body, field_name=name, gap=rng.randint(12, 30)
        )
        y += int(body.size * 2)
    y = max(y, photo[3]) + 40
    canvas.text(
        (margin, y), f"Address: {address(rng)}", canvas.font(max(18, body.size - 6))
    )
    if kind == "passport" and rng.random() < 0.7:
        mrz = "P<IND" + "<" * 39
        canvas.text(
            (margin, height - margin - 40),
            mrz[:44],
            canvas.font(
                26, path=next((p for p in canvas.fonts if "Mono" in p.name), None)
            ),
        )


TEMPLATES = {
    "INVOICE": (render_invoice, (1240, 1754)),
    "RECEIPT": (render_receipt, (760, 1700)),
    "APPLICATION_FORM": (render_application_form, (1240, 1754)),
    "IDENTITY_DOC": (render_id_card, (1300, 860)),
}
TYPE_WEIGHTS = {
    "INVOICE": 0.35,
    "RECEIPT": 0.30,
    "APPLICATION_FORM": 0.15,
    "IDENTITY_DOC": 0.20,
}


# --------------------------------------------------------------------------
# Degradation (phone-photo realism)
# --------------------------------------------------------------------------


def degrade(image: Image.Image, rng: random.Random) -> Image.Image:
    width, height = image.size
    if rng.random() < 0.45:
        # Photo of paper on a table: pad with a textured background.
        pad = rng.randint(30, 120)
        bg_tone = rng.choice(
            [(120, 85, 55), (70, 70, 75), (150, 140, 125), (40, 40, 45)]
        )
        background = Image.new("RGB", (width + 2 * pad, height + 2 * pad), bg_tone)
        noise = np.random.default_rng(rng.randint(0, 2**31)).normal(
            0, 12, (height + 2 * pad, width + 2 * pad, 1)
        )
        background = Image.fromarray(
            np.clip(np.asarray(background, dtype=np.float32) + noise, 0, 255).astype(
                np.uint8
            )
        )
        background.paste(image, (pad, pad))
        image = background
        width, height = image.size
    if rng.random() < 0.55:
        image = image.rotate(
            rng.uniform(-3.0, 3.0),
            resample=Image.Resampling.BICUBIC,
            expand=True,
            fillcolor=(235, 235, 235),
        )
    array = np.asarray(image, dtype=np.float32)
    if rng.random() < 0.5:
        # Uneven illumination / shadow gradient.
        h, w = array.shape[:2]
        gx = np.linspace(rng.uniform(0.7, 1.0), rng.uniform(0.85, 1.05), w)
        gy = np.linspace(rng.uniform(0.75, 1.0), rng.uniform(0.85, 1.05), h)
        array *= np.outer(gy, gx)[..., None]
    if rng.random() < 0.6:
        array += np.random.default_rng(rng.randint(0, 2**31)).normal(
            0, rng.uniform(2, 9), array.shape
        )
    image = Image.fromarray(np.clip(array, 0, 255).astype(np.uint8))
    if rng.random() < 0.4:
        image = image.filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 1.2)))
    if rng.random() < 0.3:
        scale = rng.uniform(0.6, 0.85)
        small = image.resize(
            (int(image.width * scale), int(image.height * scale)),
            Image.Resampling.BILINEAR,
        )
        image = small.resize(image.size, Image.Resampling.BILINEAR)
    if rng.random() < 0.25:
        # Burned-in camera timestamp overlay (must be labelled O).
        draw = ImageDraw.Draw(image)
        stamp = f"{rng.choice(_CITIES)} {random_date(rng).strftime('%b %d, %Y')}, {rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}"
        font_size = max(18, image.width // 40)
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", font_size)
        except OSError:
            font = ImageFont.load_default(font_size)
        draw.text(
            (20, image.height - font_size - 25),
            stamp,
            font=font,
            fill=(250, 250, 250),
            stroke_width=2,
            stroke_fill=(30, 30, 30),
        )
    return image


# --------------------------------------------------------------------------
# Label alignment
# --------------------------------------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", text.lower())


def align_labels(
    words: Sequence[str],
    boxes: Sequence[Sequence[int]],
    spans: Sequence[FieldSpan],
    canvas_size: tuple[int, int],
) -> tuple[list[str], list[str]]:
    """Assign BIO labels to OCR words by text similarity and position.

    Returns ``(labels, missing_fields)``. A field is "missing" when OCR did not
    produce a sufficiently similar word run near the rendered position.
    """

    labels = ["O"] * len(words)
    missing: list[str] = []
    width, height = canvas_size
    normalised = [_norm(word) for word in words]
    for span in spans:
        target = _norm(span.value)
        if not target:
            continue
        expected_cx = (span.bbox[0] + span.bbox[2]) / 2.0 / width * 1000.0
        expected_cy = (span.bbox[1] + span.bbox[3]) / 2.0 / height * 1000.0
        token_count = max(1, len(span.value.split()))
        best: tuple[float, float, int, int] | None = None
        for start in range(len(words)):
            for length in range(max(1, token_count - 1), token_count + 2):
                end = start + length
                if end > len(words):
                    break
                if any(labels[i] != "O" for i in range(start, end)):
                    continue
                joined = "".join(normalised[start:end])
                if not joined:
                    continue
                ratio = SequenceMatcher(None, joined, target).ratio()
                if ratio < 0.8:
                    continue
                x0 = min(boxes[i][0] for i in range(start, end))
                y0 = min(boxes[i][1] for i in range(start, end))
                x1 = max(boxes[i][2] for i in range(start, end))
                y1 = max(boxes[i][3] for i in range(start, end))
                distance = math.hypot(
                    (x0 + x1) / 2 - expected_cx, (y0 + y1) / 2 - expected_cy
                )
                if distance > 120:
                    continue
                key = (ratio, -distance, start, end)
                if best is None or key[:2] > best[:2]:
                    best = key
        if best is None:
            missing.append(span.name)
            continue
        _, _, start, end = best
        labels[start] = f"B-{span.name}"
        for index in range(start + 1, end):
            labels[index] = f"I-{span.name}"
    return labels, missing


# --------------------------------------------------------------------------
# Sample generation
# --------------------------------------------------------------------------


def generate_one(
    index: int, seed: int, out_dir: str, font_paths: list[str]
) -> dict[str, Any] | None:
    from app.config import get_settings
    from app.pipeline.ocr_engine import extract_document
    from app.pipeline.preprocess import preprocess_document

    rng = random.Random(seed * 1_000_003 + index)
    doc_type = rng.choices(list(TYPE_WEIGHTS), weights=list(TYPE_WEIGHTS.values()))[0]
    renderer, size = TEMPLATES[doc_type]
    canvas = Canvas.new(size, [Path(p) for p in font_paths], rng)
    renderer(canvas)
    image = degrade(canvas.image, rng)

    # Degradation may pad/rotate the page around its centre; shift the field
    # boxes by the resulting offset (rotation residue is absorbed by the
    # alignment distance tolerance).
    pad_x = (image.width - size[0]) / 2.0
    pad_y = (image.height - size[1]) / 2.0
    spans = [
        FieldSpan(
            span.name,
            span.value,
            (
                int(span.bbox[0] + pad_x),
                int(span.bbox[1] + pad_y),
                int(span.bbox[2] + pad_x),
                int(span.bbox[3] + pad_y),
            ),
        )
        for span in canvas.spans
    ]

    settings = get_settings()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        source = tmp_dir / ("source.jpg" if rng.random() < 0.6 else "source.png")
        if source.suffix == ".jpg":
            image.save(source, quality=rng.randint(60, 95))
        else:
            image.save(source)
        try:
            pre = preprocess_document(source, tmp_dir / "processed", settings=settings)
            ocr = extract_document(pre.pages, settings=settings)
        except Exception as exc:  # noqa: BLE001 - a failed sample is skipped
            LOGGER.debug("sample %d failed OCR: %s", index, exc)
            return None
        page = ocr.pages[0]
        words = [word.text for word in page.words]
        boxes = [list(word.normalized_bbox) for word in page.words]
        processed_size = (page.width, page.height)
        # Deskew can enlarge the canvas; express spans relative to it.
        adjust_x = (processed_size[0] - image.width) / 2.0
        adjust_y = (processed_size[1] - image.height) / 2.0
        spans = [
            FieldSpan(
                span.name,
                span.value,
                (
                    int(span.bbox[0] + adjust_x),
                    int(span.bbox[1] + adjust_y),
                    int(span.bbox[2] + adjust_x),
                    int(span.bbox[3] + adjust_y),
                ),
            )
            for span in spans
        ]
        labels, missing = align_labels(words, boxes, spans, processed_size)
        image_name = f"{index:06d}.png"
        shutil.copy(pre.pages[0].image_path, Path(out_dir) / "images" / image_name)

    return {
        "id": f"syn-{index:06d}",
        "doc_type": doc_type,
        "image": f"images/{image_name}",
        "words": words,
        "bboxes": boxes,
        "labels": labels,
        "fields": canvas.truth,
        "missing_fields": missing,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", type=Path, default=BACKEND_DIR / "data" / "synthetic")
    parser.add_argument("--count", type=int, default=1500)
    parser.add_argument("--seed", type=int, default=13)
    parser.add_argument(
        "--start-index",
        type=int,
        default=0,
        help="offset for ids (to append a held-out set)",
    )
    parser.add_argument(
        "--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2)
    )
    parser.add_argument("--fonts-dir", type=Path, default=None)
    parser.add_argument(
        "--max-missing",
        type=int,
        default=0,
        help="drop samples where more than this many fields could not be aligned to OCR words",
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("app").setLevel(logging.WARNING)

    fonts = discover_fonts(args.fonts_dir)
    if not fonts:
        LOGGER.warning(
            "No TrueType fonts found; using Pillow's default font (low variety)"
        )
    LOGGER.info("Using %d fonts", len(fonts))
    (args.out / "images").mkdir(parents=True, exist_ok=True)
    dataset_path = args.out / "dataset.jsonl"

    kept = dropped = 0
    missing_counts: dict[str, int] = {}
    with (
        dataset_path.open("a", encoding="utf-8") as handle,
        ProcessPoolExecutor(max_workers=args.workers) as pool,
    ):
        futures = [
            pool.submit(
                generate_one,
                args.start_index + i,
                args.seed,
                str(args.out),
                [str(f) for f in fonts],
            )
            for i in range(args.count)
        ]
        for done, future in enumerate(as_completed(futures), start=1):
            record = future.result()
            if record is None:
                dropped += 1
                continue
            for name in record["missing_fields"]:
                missing_counts[name] = missing_counts.get(name, 0) + 1
            if len(record["missing_fields"]) > args.max_missing:
                (args.out / record["image"]).unlink(missing_ok=True)
                dropped += 1
                continue
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            kept += 1
            if done % 100 == 0:
                LOGGER.info(
                    "%d/%d processed (kept %d, dropped %d)",
                    done,
                    args.count,
                    kept,
                    dropped,
                )
    LOGGER.info("Done: kept %d, dropped %d -> %s", kept, dropped, dataset_path)
    LOGGER.info("Fields OCR could not align (per field): %s", missing_counts)


if __name__ == "__main__":
    main()
