"""Context search over processed documents.

A query is matched against every document's extracted fields, file name,
document type and OCR text in three complementary ways:

* **keyword** – every query word found in a line (with prefix and typo
  tolerance, so ``electric`` finds ``Electricals`` and ``albrt`` finds
  ``Albert``);
* **value** – a query that is an amount (``30``, ``Rs 1,209``) or a date
  (``12/01/2027``, ``January 2027``) matches the parsed field value; and
* **semantic** – sentence embeddings (``all-MiniLM-L6-v2``) find lines with a
  related meaning even when no word is shared (``wiring`` finds
  ``Electrical Accessories``; ``medicine`` finds a pharmacy bill). These
  are labelled *related* and rank below real keyword matches.

Each document gets the score of its best line, so results carry the snippet
that explains *why* they matched. Embeddings are cached per document in the
``search_index`` table and rebuilt only when the document's text changes.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings, settings
from app.database import DocumentRecord, SearchIndexRecord
from app.enums import DocumentStatus
from app.pipeline.parsing import normalise_date, parse_amount

logger = logging.getLogger(__name__)

FIELD_LABELS: dict[str, str] = {
    "vendor_name": "Vendor",
    "customer_name": "Customer",
    "invoice_number": "Invoice number",
    "date": "Date",
    "subtotal": "Subtotal",
    "tax_amount": "Tax",
    "total_amount": "Total",
    "id_number": "ID number",
}
AMOUNT_FIELDS = frozenset({"subtotal", "tax_amount", "total_amount"})
MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]

#: Lines of OCR text indexed per document (fields are always indexed).
MAX_TEXT_LINES = 120
#: Results below this score are dropped.
MIN_SCORE = 0.35
#: Raw OCR lines are noisier than extracted fields; rank them slightly lower.
TEXT_LINE_WEIGHT = 0.9
#: Meaning-only ("related") matches score in this band, always below a
#: real keyword match, because the small embedding model is approximate.
RELATED_MIN = 0.4
RELATED_MAX = 0.6
#: A line is semantically related when its similarity is this many standard
#: deviations above the query's average similarity to all indexed lines...
RELATED_SIGMA = 2.0
#: ...and at least this similar in absolute terms.
RELATED_FLOOR = 0.34

_WORD_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class IndexedLine:
    text: str
    field_name: str | None  # None for OCR text, file name and type lines
    #: Text given to the embedding model. Field values are embedded without
    #: their "Vendor:" style label, which otherwise dominates the meaning.
    embed_text: str = ""

    def __post_init__(self) -> None:
        if not self.embed_text:
            object.__setattr__(self, "embed_text", self.text)


@dataclass
class SearchHit:
    document: DocumentRecord
    score: float
    snippet: str
    matched_field: str | None
    match_type: str  # keyword | amount | date | semantic


# --------------------------------------------------------------------------
# Document -> searchable lines
# --------------------------------------------------------------------------


def _date_words(value: str) -> str:
    try:
        parsed = date.fromisoformat(normalise_date(value) or "")
    except ValueError:
        return ""
    return f"{parsed.day} {MONTHS[parsed.month - 1]} {parsed.year}"


def document_lines(document: DocumentRecord) -> list[IndexedLine]:
    lines: list[IndexedLine] = []
    for item in sorted(document.fields, key=lambda field: field.field_name):
        value = (item.value or "").strip()
        if not value:
            continue
        label = FIELD_LABELS.get(item.field_name, item.field_name.replace("_", " "))
        text = f"{label}: {value}"
        if item.field_name == "date" and (words := _date_words(value)):
            text += f" ({words})"
        lines.append(IndexedLine(text, item.field_name, value))
    if document.document_type:
        kind = document.document_type.replace("_", " ").lower()
        lines.append(IndexedLine(f"Document type: {kind}", None))
    lines.append(IndexedLine(f"File: {document.original_filename}", None))
    seen = {line.text.lower() for line in lines}
    for raw in (document.raw_text or "").splitlines():
        text = " ".join(raw.split())
        # Skip OCR debris: too short or mostly non-letters.
        letters = sum(char.isalnum() for char in text)
        if len(text) < 3 or letters < 0.6 * len(text) or text.lower() in seen:
            continue
        seen.add(text.lower())
        lines.append(IndexedLine(text[:200], None))
        if len(lines) >= MAX_TEXT_LINES + len(document.fields) + 2:
            break
    return lines


def _signature(lines: list[IndexedLine], model_name: str) -> str:
    digest = hashlib.sha256(model_name.encode())
    for line in lines:
        digest.update(b"\x00" + line.embed_text.encode())
    return digest.hexdigest()


# --------------------------------------------------------------------------
# Keyword and value matching
# --------------------------------------------------------------------------


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def _word_matches(query_word: str, line_words: list[str]) -> float:
    best = 0.0
    for word in line_words:
        if word == query_word:
            return 1.0
        if len(query_word) >= 3 and word.startswith(query_word):
            best = max(best, 0.95)
        elif len(query_word) >= 4 and query_word in word:
            # OCR often glues words together ("ALBERTSORT").
            best = max(best, 0.85)
        elif len(query_word) >= 4 and len(word) >= 4:
            # Compare with the whole word and with its start, so typos match
            # inside OCR-glued words ("albrt" ~ "ALBERTsort").
            ratio = max(
                SequenceMatcher(None, query_word, word).ratio(),
                SequenceMatcher(None, query_word, word[: len(query_word) + 1]).ratio(),
            )
            if ratio >= 0.8:
                best = max(best, ratio * 0.9)
    return best


def keyword_score(query: str, line: str) -> float:
    query_words = _words(query)
    if not query_words:
        return 0.0
    line_words = _words(line)
    scores = [_word_matches(word, line_words) for word in query_words]
    score = sum(scores) / len(scores)
    if min(scores) == 0.0:
        # Partial matches count, but much less than matching every word.
        score *= 0.6
    elif query.lower().strip() in line.lower():
        score = min(1.0, score + 0.05)
    return score


def _query_amount(query: str) -> float | None:
    if not re.search(r"\d", query) or re.search(r"[a-z]{4,}", query.lower()):
        return None
    if re.fullmatch(r"\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\s*", query):
        return None
    return parse_amount(query)


def value_match(query: str, line: IndexedLine) -> tuple[float, str] | None:
    """Exact match of an amount or date query against a field value."""

    if line.field_name in AMOUNT_FIELDS:
        wanted = _query_amount(query)
        value = line.text.split(":", 1)[-1]
        found = parse_amount(value)
        if wanted is not None and found is not None and abs(wanted - found) < 0.005:
            return 1.0, "amount"
    if line.field_name == "date":
        wanted_date = normalise_date(query.strip())
        if wanted_date and wanted_date in line.text:
            return 1.0, "date"
    return None


# --------------------------------------------------------------------------
# Semantic encoder
# --------------------------------------------------------------------------


class SemanticEncoder:
    """Lazily loaded sentence-embedding model (mean pooled, L2 normalised)."""

    def __init__(self, config: Settings) -> None:
        self.model_name = config.search_model_name
        self.device = config.search_device
        self._lock = threading.Lock()
        self._tokenizer = None
        self._model = None
        self.error: str | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> bool:
        if self._model is not None:
            return True
        if self.error is not None:
            return False
        with self._lock:
            if self._model is not None:
                return True
            try:
                from transformers import AutoModel, AutoTokenizer

                tokenizer = AutoTokenizer.from_pretrained(self.model_name)
                model = AutoModel.from_pretrained(self.model_name)
                model.to(self.device).eval()
            except Exception as exc:  # noqa: BLE001 - search degrades to keywords
                self.error = f"{type(exc).__name__}: {exc}"
                logger.warning("Semantic search unavailable: %s", self.error)
                return False
            self._tokenizer, self._model = tokenizer, model
            logger.info("Semantic search model %s loaded", self.model_name)
            return True

    def encode(self, texts: list[str]) -> np.ndarray | None:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        if not self.load():
            return None
        import torch

        vectors: list[torch.Tensor] = []
        with self._lock, torch.inference_mode():
            for start in range(0, len(texts), 64):
                batch = self._tokenizer(
                    texts[start : start + 64],
                    padding=True,
                    truncation=True,
                    max_length=64,
                    return_tensors="pt",
                ).to(self.device)
                hidden = self._model(**batch).last_hidden_state
                mask = batch["attention_mask"].unsqueeze(-1).to(hidden.dtype)
                pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
                vectors.append(torch.nn.functional.normalize(pooled, dim=-1).cpu())
        return torch.cat(vectors).numpy().astype(np.float32)


_encoder: SemanticEncoder | None = None
_encoder_lock = threading.Lock()


def get_encoder() -> SemanticEncoder | None:
    global _encoder
    with _encoder_lock:
        if _encoder is None:
            if not settings.enable_semantic_search:
                return None
            _encoder = SemanticEncoder(settings)
        return _encoder


def set_encoder(encoder: SemanticEncoder | None) -> None:
    """Replace the encoder (used by tests)."""

    global _encoder
    with _encoder_lock:
        _encoder = encoder


# --------------------------------------------------------------------------
# Index cache and search
# --------------------------------------------------------------------------


def _line_vectors(
    db: Session,
    document: DocumentRecord,
    lines: list[IndexedLine],
    encoder: SemanticEncoder,
) -> np.ndarray | None:
    signature = _signature(lines, encoder.model_name)
    cached = db.get(SearchIndexRecord, document.id)
    if cached is not None and cached.signature == signature and cached.vectors:
        vectors = np.frombuffer(cached.vectors, dtype=np.float32)
        if lines and vectors.size % len(lines) == 0:
            return vectors.reshape(len(lines), -1)
    vectors = encoder.encode([line.embed_text for line in lines])
    if vectors is None:
        return None
    if cached is None:
        cached = SearchIndexRecord(document_id=document.id)
        db.add(cached)
    cached.signature = signature
    cached.model_name = encoder.model_name
    cached.lines = [line.text for line in lines]
    cached.vectors = vectors.tobytes()
    return vectors


def _wants_semantic(query: str) -> bool:
    """Numbers and dates have no useful 'meaning' for the embedding model."""

    letters = sum(char.isalpha() for char in query)
    digits = sum(char.isdigit() for char in query)
    words = set(_words(query))
    month_like = any(
        month.startswith(word) for word in words if len(word) >= 3 for month in MONTHS
    )
    return letters >= 3 and digits == 0 and not month_like


def _related_strength(similarity: float, threshold: float) -> float:
    if similarity < threshold:
        return 0.0
    gain = min(1.0, (similarity - threshold) / 0.2)
    return RELATED_MIN + gain * (RELATED_MAX - RELATED_MIN)


def search_documents(
    db: Session,
    query: str,
    *,
    limit: int = 20,
    document_type: str | None = None,
    status: str | None = None,
) -> tuple[list[SearchHit], str]:
    """Return ranked hits and the search mode used (``semantic``/``keyword``)."""

    query = " ".join(query.split())
    if not query:
        return [], "keyword"
    statement = (
        select(DocumentRecord)
        .options(selectinload(DocumentRecord.fields))
        .where(DocumentRecord.status.notin_([DocumentStatus.PROCESSING.value]))
        .order_by(DocumentRecord.created_at.desc())
        .limit(settings.search_max_candidates)
    )
    if document_type:
        statement = statement.where(DocumentRecord.document_type == document_type)
    if status:
        statement = statement.where(DocumentRecord.status == status)
    documents = list(db.scalars(statement).all())
    indexed = [(document, document_lines(document)) for document in documents]

    encoder = get_encoder()
    query_vector = None
    if encoder is not None and _wants_semantic(query):
        query_vector = encoder.encode([query])
    mode = "semantic" if encoder is not None and encoder.loaded else "keyword"

    similarities: dict[str, np.ndarray] = {}
    threshold = 1.0
    if query_vector is not None and encoder is not None:
        for document, lines in indexed:
            vectors = _line_vectors(db, document, lines, encoder) if lines else None
            if vectors is not None and vectors.shape[0] == len(lines):
                similarities[document.id] = vectors @ query_vector[0]
        db.commit()  # persist refreshed embeddings
        if similarities:
            pooled = np.concatenate(list(similarities.values()))
            threshold = max(
                RELATED_FLOOR, float(pooled.mean() + RELATED_SIGMA * pooled.std())
            )

    hits: list[SearchHit] = []
    for document, lines in indexed:
        sims = similarities.get(document.id)
        best: SearchHit | None = None
        for index, line in enumerate(lines):
            weight = 1.0 if line.field_name else TEXT_LINE_WEIGHT
            candidates: list[tuple[float, str]] = []
            if (exact := value_match(query, line)) is not None:
                candidates.append(exact)
            candidates.append((keyword_score(query, line.text) * weight, "keyword"))
            if sims is not None:
                related = _related_strength(float(sims[index]), threshold)
                candidates.append((related, "related"))
            score, kind = max(candidates, key=lambda candidate: candidate[0])
            if best is None or score > best.score:
                best = SearchHit(document, score, line.text, line.field_name, kind)
        if best is not None and best.score >= MIN_SCORE:
            best.score = round(min(1.0, best.score), 4)
            hits.append(best)
    hits.sort(key=lambda hit: (-hit.score, -hit.document.created_at.timestamp()))
    return hits[:limit], mode
