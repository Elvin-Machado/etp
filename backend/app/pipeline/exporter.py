"""Consolidated CSV and Excel reports for verified documents."""

from __future__ import annotations

import csv
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings, get_settings
from app.database import DocumentRecord
from app.enums import DocumentStatus
from app.pipeline.parsing import parse_amount

logger = logging.getLogger(__name__)

EXPORT_COLUMNS: tuple[str, ...] = (
    "document_id",
    "original_filename",
    "document_type",
    "invoice_number",
    "vendor_name",
    "customer_name",
    "date",
    "id_number",
    "subtotal",
    "tax_amount",
    "total_amount",
    "classification_confidence",
    "average_field_confidence",
    "processing_time_ms",
    "status",
    "created_at",
    "reviewed_at",
)

FIELD_COLUMNS = (
    "invoice_number",
    "vendor_name",
    "customer_name",
    "date",
    "id_number",
    "subtotal",
    "tax_amount",
    "total_amount",
)

_FORMULA_PREFIXES = ("=", "+", "-", "@")


@dataclass(slots=True)
class ExportResult:
    path: Path
    row_count: int
    generated_at: datetime


def _safe_text(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _load_rows(db: Session) -> list[dict[str, Any]]:
    statement = (
        select(DocumentRecord)
        .where(DocumentRecord.status == DocumentStatus.VERIFIED.value)
        .options(selectinload(DocumentRecord.fields))
        .order_by(DocumentRecord.created_at.asc())
    )
    documents = list(db.scalars(statement).all())
    rows: list[dict[str, Any]] = []
    for document in documents:
        field_map = {field.field_name: field for field in document.fields}
        row: dict[str, Any] = {
            "document_id": document.id,
            "original_filename": document.original_filename,
            "document_type": document.document_type or "",
            "classification_confidence": document.classification_confidence,
            "processing_time_ms": document.processing_time_ms,
            "status": document.status,
            "created_at": document.created_at,
            "reviewed_at": document.reviewed_at,
        }
        for field_name in FIELD_COLUMNS:
            row[field_name] = (
                field_map[field_name].value if field_name in field_map else ""
            )
        confidences = [
            field.confidence for field in document.fields if field.value.strip()
        ]
        row["average_field_confidence"] = (
            round(mean(confidences), 4) if confidences else None
        )
        rows.append(row)
    return rows


def _timestamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")


def generate_csv(
    db: Session,
    *,
    destination: Path | None = None,
    settings: Settings | None = None,
) -> ExportResult:
    """Write all verified documents to a UTF-8 CSV file."""

    cfg = settings or get_settings()
    cfg.export_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(UTC)
    path = destination or cfg.export_dir / f"idp_verified_{_timestamp()}.csv"
    rows = _load_rows(db)

    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(EXPORT_COLUMNS))
        writer.writeheader()
        for row in rows:
            serialised: dict[str, str] = {}
            for column in EXPORT_COLUMNS:
                value = row.get(column)
                if isinstance(value, datetime):
                    value = value.isoformat()
                elif isinstance(value, float):
                    value = f"{value:.4f}" if "confidence" in column else f"{value:.2f}"
                serialised[column] = _safe_text(value)
            writer.writerow(serialised)

    logger.info("CSV export generated at %s with %d rows", path, len(rows))
    return ExportResult(path=path, row_count=len(rows), generated_at=generated_at)


def _summary_rows(rows: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    by_type: dict[str, int] = {}
    for row in rows:
        doc_type = str(row.get("document_type") or "UNKNOWN")
        by_type[doc_type] = by_type.get(doc_type, 0) + 1
    confidences = [
        float(row["average_field_confidence"])
        for row in rows
        if row.get("average_field_confidence") is not None
    ]
    processing_times = [
        int(row["processing_time_ms"])
        for row in rows
        if row.get("processing_time_ms") is not None
    ]
    summary: list[tuple[str, Any]] = [
        ("Verified documents", len(rows)),
        (
            "Average field confidence",
            round(mean(confidences), 4) if confidences else 0.0,
        ),
        (
            "Average processing time (ms)",
            round(mean(processing_times), 2) if processing_times else 0.0,
        ),
    ]
    for doc_type in sorted(by_type):
        summary.append((f"Documents: {doc_type}", by_type[doc_type]))
    return summary


def generate_excel(
    db: Session,
    *,
    destination: Path | None = None,
    settings: Settings | None = None,
) -> ExportResult:
    """Write all verified documents to a formatted XLSX workbook."""

    cfg = settings or get_settings()
    cfg.export_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(UTC)
    path = destination or cfg.export_dir / f"idp_verified_{_timestamp()}.xlsx"
    rows = _load_rows(db)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Verified Documents"
    summary_sheet = workbook.create_sheet("Summary")

    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(color="FFFFFF", bold=True)
    thin_gray = Side(style="thin", color="D9E1F2")
    border = Border(left=thin_gray, right=thin_gray, top=thin_gray, bottom=thin_gray)
    amount_format = "#,##0.00"
    confidence_format = "0.00%"

    for column_index, column_name in enumerate(EXPORT_COLUMNS, start=1):
        cell = sheet.cell(row=1, column=column_index, value=column_name)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    for row_index, row in enumerate(rows, start=2):
        for column_index, column_name in enumerate(EXPORT_COLUMNS, start=1):
            value = row.get(column_name)
            if column_name in {"subtotal", "tax_amount", "total_amount"}:
                numeric = parse_amount(value) if value not in (None, "") else None
                cell = sheet.cell(row=row_index, column=column_index, value=numeric)
                if numeric is not None:
                    cell.number_format = amount_format
            elif column_name in {
                "classification_confidence",
                "average_field_confidence",
            }:
                numeric = float(value) if value is not None else None
                cell = sheet.cell(row=row_index, column=column_index, value=numeric)
                if numeric is not None:
                    cell.number_format = confidence_format
            elif column_name in {"created_at", "reviewed_at"}:
                cell = sheet.cell(
                    row=row_index,
                    column=column_index,
                    value=_naive_utc(value) if isinstance(value, datetime) else value,
                )
                cell.number_format = "yyyy-mm-dd hh:mm"
            elif column_name == "processing_time_ms":
                cell = sheet.cell(
                    row=row_index,
                    column=column_index,
                    value=int(value) if value is not None else None,
                )
            else:
                cell = sheet.cell(
                    row=row_index,
                    column=column_index,
                    value=_safe_text(value),
                )
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=False)

    for column_index, column_name in enumerate(EXPORT_COLUMNS, start=1):
        max_length = len(column_name)
        for row_index in range(2, len(rows) + 2):
            value = sheet.cell(row=row_index, column=column_index).value
            if value is not None:
                max_length = max(max_length, len(str(value)))
        width = min(55, max(12, max_length + 2))
        sheet.column_dimensions[get_column_letter(column_index)].width = width

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = (
        f"A1:{get_column_letter(len(EXPORT_COLUMNS))}{len(rows) + 1}"
    )
    sheet.row_dimensions[1].height = 24

    summary_sheet["A1"] = "IDP Verified Documents Report"
    summary_sheet["A1"].font = Font(size=16, bold=True, color="1F4E78")
    summary_sheet["A2"] = "Generated (UTC)"
    summary_sheet["B2"] = generated_at.replace(tzinfo=None)
    summary_sheet["B2"].number_format = "yyyy-mm-dd hh:mm:ss"
    summary_sheet["A3"] = "Confidence threshold"
    summary_sheet["B3"] = cfg.confidence_threshold
    summary_sheet["B3"].number_format = "0.00%"

    start_row = 5
    for offset, (label, value) in enumerate(_summary_rows(rows)):
        label_cell = summary_sheet.cell(row=start_row + offset, column=1, value=label)
        value_cell = summary_sheet.cell(row=start_row + offset, column=2, value=value)
        label_cell.font = Font(bold=True)
        value_cell.alignment = Alignment(horizontal="right")
        if "confidence" in label.lower() and isinstance(value, float):
            value_cell.number_format = confidence_format
    summary_sheet.column_dimensions["A"].width = 36
    summary_sheet.column_dimensions["B"].width = 24

    workbook.save(path)
    logger.info("Excel export generated at %s with %d rows", path, len(rows))
    return ExportResult(path=path, row_count=len(rows), generated_at=generated_at)
