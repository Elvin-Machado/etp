"""End-to-end API tests for processing, review, export, and metrics."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from app.enums import SCHEMA_FIELDS_BY_TYPE, DocumentType
from app.main import app

pytestmark = pytest.mark.skipif(
    shutil.which("tesseract") is None,
    reason="Tesseract OCR is required for end-to-end processing tests",
)


def _invoice_image(path: Path) -> Path:
    image = Image.new("RGB", (1600, 2000), "white")
    draw = ImageDraw.Draw(image)
    try:
        regular = ImageFont.truetype("/usr/share/fonts/TTF/DejaVuSans.ttf", 40)
        bold = ImageFont.truetype("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf", 64)
    except OSError:  # pragma: no cover - depends on host fonts
        regular = ImageFont.load_default()
        bold = regular

    draw.text((90, 80), "ACME OFFICE SUPPLIES", font=bold, fill="black")
    draw.text((90, 170), "123 Market Street, Springfield", font=regular, fill="black")
    draw.text((1050, 90), "INVOICE", font=bold, fill="black")
    draw.text((90, 330), "Invoice Number: INV-2026-0042", font=regular, fill="black")
    draw.text((90, 400), "Date: 05/14/2026", font=regular, fill="black")
    draw.text((90, 470), "Bill To: Northwind Traders", font=regular, fill="black")
    draw.line((90, 600, 1500, 600), fill="black", width=2)
    draw.text((90, 650), "Ergonomic office chair", font=regular, fill="black")
    draw.text((1250, 650), "$640.00", font=regular, fill="black")
    draw.text((90, 730), "Standing desk", font=regular, fill="black")
    draw.text((1250, 730), "$480.00", font=regular, fill="black")
    draw.line((900, 860, 1500, 860), fill="black", width=2)
    draw.text((900, 900), "Subtotal:", font=regular, fill="black")
    draw.text((1260, 900), "$1,120.00", font=regular, fill="black")
    draw.text((900, 980), "Tax (10%):", font=regular, fill="black")
    draw.text((1260, 980), "$112.00", font=regular, fill="black")
    draw.text((900, 1060), "Total:", font=bold, fill="black")
    draw.text((1260, 1060), "$1,232.00", font=bold, fill="black")
    image.save(path)
    return path


def _application_form_image(path: Path) -> Path:
    image = Image.new("RGB", (1400, 1000), "white")
    draw = ImageDraw.Draw(image)
    try:
        bold = ImageFont.truetype("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf", 64)
    except OSError:  # pragma: no cover - depends on host fonts
        bold = ImageFont.load_default()

    draw.text((90, 90), "APPLICATION FORM", font=bold, fill="black")
    image.save(path)
    return path


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_health_and_root(client: TestClient) -> None:
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert client.get("/").status_code == 200


def test_process_review_export_and_metrics(client: TestClient, tmp_path: Path) -> None:
    invoice = _invoice_image(tmp_path / "invoice.png")
    with invoice.open("rb") as handle:
        response = client.post(
            "/api/v1/documents/process",
            files=[("files", ("invoice.png", handle, "image/png"))],
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["processed_count"] == 1
    assert payload["failed_count"] == 0
    assert payload["total_processing_time_ms"] >= 0

    document = payload["documents"][0]
    assert document["document_type"] == "INVOICE"
    assert document["page_count"] == 1
    assert (
        tuple(field["field_name"] for field in document["fields"])
        == (SCHEMA_FIELDS_BY_TYPE[DocumentType.INVOICE])
    )
    assert {field["field_name"] for field in document["fields"]} >= {
        "invoice_number",
        "vendor_name",
        "date",
        "total_amount",
    }

    unknown = client.patch(
        f"/api/v1/documents/{document['id']}/review",
        json={"fields": [{"field_name": "bogus", "value": "x"}]},
    )
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["unknown_fields"] == ["bogus"]

    review_payload = {
        "fields": [
            {"field_name": field["field_name"], "value": field["value"]}
            for field in document["fields"]
        ],
        "reviewer": "pytest",
        "review_notes": "Verified against source",
    }
    reviewed = client.patch(
        f"/api/v1/documents/{document['id']}/review", json=review_payload
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["status"] == "VERIFIED"
    assert reviewed.json()["reviewed_by"] == "pytest"
    assert len(reviewed.json()["validation_history"]) == 2

    listing = client.get("/api/v1/documents", params={"status": "VERIFIED"})
    assert listing.status_code == 200
    assert listing.json()["total"] == 1

    detail = client.get(f"/api/v1/documents/{document['id']}")
    assert detail.status_code == 200
    assert detail.json()["validation"]["status"] == "VERIFIED"

    csv_response = client.get("/api/v1/export/csv")
    assert csv_response.status_code == 200
    assert csv_response.content.startswith(b"\xef\xbb\xbf")
    assert b"invoice_number" in csv_response.content

    excel_response = client.get("/api/v1/export/excel")
    assert excel_response.status_code == 200
    assert excel_response.content.startswith(b"PK")

    metrics = client.get("/api/v1/metrics").json()
    assert metrics["total_documents"] == 1
    assert metrics["verified_count"] == 1
    assert metrics["documents_by_type"]["INVOICE"] == 1
    # Verified by a person, so it is not straight-through processing.
    assert metrics["auto_verified_count"] == 0
    assert metrics["human_verified_count"] == 1
    assert metrics["straight_through_processing_rate"] == 0.0
    # Average confidence reflects the machine output, not the reviewer's 1.0.
    assert 0.0 < metrics["avg_field_confidence"] < 1.0
    # The reviewer kept every extracted value, so the AI was fully right.
    assert metrics["ai_field_accuracy"] == 1.0
    assert metrics["estimated_manual_minutes_saved"] == pytest.approx(
        metrics["manual_minutes_per_document"]
    )


def test_missing_fields_are_editable_and_review_can_verify(
    client: TestClient, tmp_path: Path
) -> None:
    form = _application_form_image(tmp_path / "application_form.png")
    with form.open("rb") as handle:
        response = client.post(
            "/api/v1/documents/process",
            files=[("files", ("application_form.png", handle, "image/png"))],
        )

    assert response.status_code == 200
    document = response.json()["documents"][0]
    assert document["document_type"] == "APPLICATION_FORM"
    assert document["status"] == "NEEDS_REVIEW"

    field_map = {field["field_name"]: field for field in document["fields"]}
    assert tuple(field_map) == SCHEMA_FIELDS_BY_TYPE[DocumentType.APPLICATION_FORM]
    assert field_map["customer_name"]["value"] == ""
    assert field_map["customer_name"]["source"] == "SCHEMA"
    assert field_map["date"]["value"] == ""
    assert field_map["id_number"]["value"] == ""

    before = client.get("/api/v1/metrics").json()
    reviewed = client.patch(
        f"/api/v1/documents/{document['id']}/review",
        json={
            "fields": [
                {"field_name": "customer_name", "value": "Jane Doe"},
                {"field_name": "date", "value": "2026-05-14"},
                {"field_name": "id_number", "value": "A1234567"},
            ],
            "reviewer": "pytest",
        },
    )

    assert reviewed.status_code == 200
    assert reviewed.json()["status"] == "VERIFIED"
    reviewed_fields = {
        field["field_name"]: field for field in reviewed.json()["fields"]
    }
    assert reviewed_fields["customer_name"]["value"] == "Jane Doe"
    assert reviewed_fields["customer_name"]["source"] == "HUMAN"

    # Every value was typed by the reviewer: no AI accuracy, no time saved.
    after = client.get("/api/v1/metrics").json()
    assert after["human_verified_count"] == before["human_verified_count"] + 1
    assert after["reviewed_field_count"] == before["reviewed_field_count"] + 3
    assert after["estimated_manual_minutes_saved"] == pytest.approx(
        before["estimated_manual_minutes_saved"]
    )


def test_document_type_can_be_corrected(client: TestClient, tmp_path: Path) -> None:
    form = _application_form_image(tmp_path / "application_form.png")
    with form.open("rb") as handle:
        response = client.post(
            "/api/v1/documents/process",
            files=[("files", ("application_form.png", handle, "image/png"))],
        )
    document = response.json()["documents"][0]
    assert document["document_type"] == "APPLICATION_FORM"

    changed = client.patch(
        f"/api/v1/documents/{document['id']}/type",
        json={"document_type": "INVOICE"},
    )
    assert changed.status_code == 200
    body = changed.json()
    assert body["document_type"] == "INVOICE"
    assert body["classification_confidence"] == 1.0
    assert body["status"] == "NEEDS_REVIEW"
    names = [field["field_name"] for field in body["fields"]]
    # The invoice schema is now offered for review; empty fields that only
    # belonged to the application-form schema are gone.
    assert names[: len(SCHEMA_FIELDS_BY_TYPE[DocumentType.INVOICE])] == list(
        SCHEMA_FIELDS_BY_TYPE[DocumentType.INVOICE]
    )
    assert "id_number" not in names
    # Not a review: the document is not marked as reviewed.
    assert body["reviewed_at"] is None

    missing = client.patch(
        "/api/v1/documents/does-not-exist/type", json={"document_type": "INVOICE"}
    )
    assert missing.status_code == 404


def test_corrupt_upload_returns_failed_document(client: TestClient) -> None:
    response = client.post(
        "/api/v1/documents/process",
        files=[("files", ("broken.png", b"not-an-image", "image/png"))],
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["failed_count"] == 1
    document = payload["documents"][0]
    assert document["status"] == "FAILED"
    assert document["error_message"]


def test_unsupported_extension_is_rejected(client: TestClient) -> None:
    response = client.post(
        "/api/v1/documents/process",
        files=[("files", ("notes.txt", b"hello", "text/plain"))],
    )
    assert response.status_code == 200
    document = response.json()["documents"][0]
    assert document["status"] == "FAILED"
    assert "Unsupported file extension" in document["error_message"]
