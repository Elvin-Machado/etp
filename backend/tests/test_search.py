"""Context search: keyword, typo, amount, date and meaning-based matches."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.database import (
    DocumentRecord,
    ExtractedFieldRecord,
    SearchIndexRecord,
    SessionLocal,
    init_db,
)
from app.main import app
from app.search import keyword_score, search_documents, set_encoder

TAG = uuid.uuid4().hex[:6]  # isolates these documents in the shared test DB


def _add_document(name: str, fields: dict[str, str], raw_text: str = "") -> str:
    with SessionLocal() as db:
        document = DocumentRecord(
            original_filename=f"{TAG}-{name}.jpg",
            stored_filename="source.jpg",
            file_path="/nonexistent",
            document_type="INVOICE",
            status="VERIFIED",
            raw_text=raw_text,
        )
        document.fields = [
            ExtractedFieldRecord(field_name=key, value=value, confidence=0.95)
            for key, value in fields.items()
        ]
        db.add(document)
        db.commit()
        return document.id


@pytest.fixture(scope="module")
def documents() -> dict[str, str]:
    init_db()
    return {
        "electrical": _add_document(
            "electrical",
            {
                "vendor_name": f"Sri Electrical Accessories {TAG}",
                "date": "2026-12-04",
                "total_amount": "1,960.00",
            },
            raw_text="Sri Electrical Accessories\nLED bulb 9W 4 Nos\nWire 1.5 sq mm",
        ),
        "pharmacy": _add_document(
            "pharmacy",
            {
                "vendor_name": f"Apollo Pharmacy {TAG}",
                "date": "2027-01-12",
                "total_amount": "Rs. 412.50",
            },
        ),
    }


def _ids(query: str) -> list[str]:
    with SessionLocal() as db:
        hits, _ = search_documents(db, query, limit=50)
        return [hit.document.id for hit in hits]


def test_keyword_score_tolerates_prefixes_typos_and_glued_words() -> None:
    assert keyword_score("electric", "Sri Electrical Accessories") >= 0.9
    assert keyword_score("electricl", "Sri Electrical Accessories") >= 0.8
    assert keyword_score("albrt", "e ALBERTSORT") >= 0.8
    assert keyword_score("pharmacy", "Sri Electrical Accessories") == 0.0


def test_search_by_word_amount_and_date(documents: dict[str, str]) -> None:
    assert _ids(f"electrical {TAG}")[0] == documents["electrical"]
    assert documents["electrical"] in _ids("led bulb")
    assert documents["pharmacy"] in _ids("412.50")
    assert documents["pharmacy"] in _ids("Rs 412.5")
    assert documents["electrical"] in _ids("1960")
    assert documents["pharmacy"] in _ids("12/01/2027")
    assert documents["pharmacy"] in _ids("january 2027")
    assert documents["electrical"] not in _ids(f"pharmacy {TAG}")


class _FakeEncoder:
    """Maps texts onto two 'topics' so meaning-based matching is testable."""

    model_name = "fake-encoder"
    loaded = True

    def encode(self, texts: list[str]) -> np.ndarray:
        topics = {"medicine": 0, "pharmacy": 0, "electrical": 1, "wiring": 1}
        rows = []
        for text in texts:
            vector = np.full(3, 0.01, dtype=np.float32)
            for word, topic in topics.items():
                if word in text.lower():
                    vector[topic] = 1.0
            rows.append(vector / np.linalg.norm(vector))
        return np.stack(rows)


def test_related_matches_rank_below_keyword_matches(documents: dict[str, str]) -> None:
    set_encoder(_FakeEncoder())  # type: ignore[arg-type]
    try:
        with SessionLocal() as db:
            hits, mode = search_documents(db, "medicine", limit=50)
            assert mode == "semantic"
            by_id = {hit.document.id: hit for hit in hits}
            hit = by_id[documents["pharmacy"]]
            assert hit.match_type == "related"
            assert hit.score <= 0.6
            assert documents["electrical"] not in by_id
            # Embeddings are cached per document.
            assert db.get(SearchIndexRecord, documents["pharmacy"]) is not None
    finally:
        set_encoder(None)


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_search_endpoint(client: TestClient, documents: dict[str, str]) -> None:
    response = client.get("/api/v1/search", params={"q": f"apollo {TAG}"})
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "keyword"
    first = body["items"][0]
    assert first["document"]["id"] == documents["pharmacy"]
    assert first["matched_field"] == "vendor_name"
    assert {item["field_name"] for item in first["key_fields"]} >= {
        "vendor_name",
        "total_amount",
    }
    assert client.get("/api/v1/search", params={"q": ""}).status_code == 422
