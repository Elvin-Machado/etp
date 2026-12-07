# Intelligent Document Processing & Automation System (IDP)

Production-oriented FastAPI backend for ingesting invoices, receipts,
application forms, and identity documents. The pipeline converts PDFs/images to
clean page images, runs Tesseract OCR, classifies the document, extracts
structured fields with fine-tuned LayoutLMv3 models merged with deterministic
heuristics (heuristics alone when no checkpoint is deployed), validates
business rules, routes uncertain documents to human review, and exports
verified records.

## Features

- PDF/image ingestion with corruption and file-signature checks
- OpenCV preprocessing: grayscale, Hough/projection deskew, CLAHE contrast
  enhancement (the page OCR and the model read), plus a binarised artifact
- Tesseract word OCR with pixel and LayoutLMv3-normalised 0–1000 boxes
- Document-type classification: explainable keyword cues ensembled with a
  fine-tuned `LayoutLMv3ForSequenceClassification`; disagreement lowers the
  confidence, and an uncertain type always goes to human review
- Field extraction: fine-tuned `LayoutLMv3ForTokenClassification` (text +
  layout + page image) run over overlapping word windows, merged field by field
  with a regex/layout heuristic extractor. Agreement raises confidence
  (`source: ENSEMBLE`), disagreement lowers it so a person checks the value
- Heuristics ignore burned-in phone-camera timestamps and score letterhead
  vendor names by print size; amounts support `Rs.`, `₹`, `INR` and Indian
  lakh grouping (`1,23,456.00`), including amounts printed after a tax rate
  (`GST 18% 342.00`)
- Ambiguous dates (`03/12/22`) follow `DATE_ORDER` (default day-first)
- Rule engine: mandatory fields, date formats, amount parsing, subtotal + tax =
  total within 1.0, per-field confidence ≥ 0.85, document-type confidence ≥ 0.85
- Human-in-the-loop review endpoint that re-runs validation and promotes to
  `VERIFIED` when rules pass
- Styled XLSX and UTF-8 CSV exports of verified documents
- Metrics that separate automation from human work: auto-verified vs
  human-verified documents, AI field accuracy measured on reviewed documents,
  machine-only average confidence, fields per extraction source, and time saved
  credited only for values the AI got right
- SQLite WAL mode, startup recovery of interrupted jobs, typed Pydantic v2 API

## Project layout

```text
backend/
├── app/
│   ├── main.py                 # FastAPI app, CORS, lifespan, static /files mount
│   ├── config.py               # pydantic-settings configuration
│   ├── database.py             # engine, sessions, ORM models, startup recovery
│   ├── schemas.py              # Pydantic v2 API models
│   ├── enums.py                # document types, statuses, field sources
│   ├── api/
│   │   ├── routes_documents.py # REST endpoints
│   │   └── serializers.py      # ORM → schema conversion
│   └── pipeline/
│       ├── preprocess.py       # PDF-to-image, denoise, deskew, binarise
│       ├── ocr_engine.py       # pytesseract image_to_data
│       ├── classifier.py       # explainable document classifier
│       ├── extractor.py        # LayoutLMv3 + heuristic extraction
│       ├── validator.py        # business rules and routing
│       ├── exporter.py         # CSV/XLSX reports
│       ├── parsing.py          # shared date/money parsing
│       └── runner.py           # end-to-end orchestration
├── tests/
│   ├── conftest.py             # isolated database/storage for tests
│   ├── test_api.py             # end-to-end API tests
│   ├── test_parsing.py
│   ├── test_preprocess.py
│   └── test_validator.py
├── requirements.txt
├── requirements-dev.txt
├── .env.example
└── README.md
```

## System dependencies

- Python 3.12
- Tesseract OCR (`tesseract-ocr`, plus language packs if needed)
- Poppler utilities for `pdf2image` (`poppler-utils`)

Debian/Ubuntu:

```bash
sudo apt-get update
sudo apt-get install -y tesseract-ocr poppler-utils
```

## Configuration

Copy `backend/.env.example` to `backend/.env` and adjust values.

Important settings:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./idp.db` | SQLAlchemy URL; relative SQLite paths resolve under `backend/` |
| `CONFIDENCE_THRESHOLD` | `0.85` | Minimum field confidence for auto-verification |
| `UPLOAD_DIR` | `./uploads` | Source and processed page artifacts |
| `MODEL_CHECKPOINT_PATH` | `./models/layoutlmv3-idp` | Fine-tuned LayoutLMv3 checkpoint directory |
| `ENABLE_LAYOUTLM` | `true` | Set `false` to always use heuristics |
| `CLASSIFIER_CHECKPOINT_PATH` | `./models/layoutlmv3-idp-cls` | Fine-tuned document-type classifier |
| `ENABLE_LAYOUTLM_CLASSIFIER` | `true` | Set `false` to classify with keywords only |
| `DATE_ORDER` | `DMY` | How ambiguous numeric dates are read (`DMY` or `MDY`) |
| `MAX_UPLOAD_SIZE_MB` | `25` | Per-file limit |
| `MANUAL_MINUTES_PER_DOCUMENT` | `6.0` | Used for estimated time saved |
| `API_V1_PREFIX` | `/api/v1` | API route prefix |
| `CORS_ORIGINS` | `*` | Comma-separated origins or wildcard |

### LayoutLMv3 models

Two optional checkpoints are loaded at startup (`GET /health` reports whether
they are loaded and which extraction mode is active):

| Directory | Model | Used by |
| --- | --- | --- |
| `models/layoutlmv3-idp/` | `LayoutLMv3ForTokenClassification`, BIO labels for the 8 backend fields | `app/pipeline/extractor.py` |
| `models/layoutlmv3-idp-cls/` | `LayoutLMv3ForSequenceClassification`, labels = the 4 document types | `app/pipeline/classifier.py` |

If a folder is missing or its labels do not match, the backend logs why and
falls back to heuristics / keyword classification; the API keeps working.
Model weights are not committed (`models/` is git-ignored), so every machine
must train or copy them.

### Training the models

Public datasets such as FUNSD do not contain invoice numbers, totals, tax or
ID numbers, so the models are trained on generated documents that go through
the **same preprocessing and Tesseract OCR as production**:

```bash
# 1. Render ~2,400 labelled invoices/receipts/forms/ID cards (multi-core)
python training/generate_synthetic.py --out data/synthetic --count 2400
# 2. A separate held-out set for honest evaluation (nothing filtered out)
python training/generate_synthetic.py --out data/synthetic_test --count 300 \
    --seed 99 --start-index 500000 --max-missing 99
# 3. Fine-tune (GPU strongly recommended; fits a 6 GB card at batch size 2)
python training/finetune_layoutlmv3.py --data data/synthetic/dataset.jsonl --task extract --epochs 5
python training/finetune_layoutlmv3.py --data data/synthetic/dataset.jsonl --task classify --epochs 2
# 4. Measure the full pipeline, heuristics-only vs with the models
python training/evaluate_pipeline.py --data data/synthetic_test/dataset.jsonl --mode heuristics
python training/evaluate_pipeline.py --data data/synthetic_test/dataset.jsonl --mode model
```

The generator varies fonts, layouts, label wording, currency formats, GST
splits, rotation, blur, noise, lighting, table-top backgrounds and camera
timestamp overlays. Each checkpoint folder gets a `training_metrics.json`.

**Adapting to your own documents:** synthetic data teaches the layout
concepts, but the best accuracy comes from adding a few hundred real,
hand-labelled pages from your own document population. Put them in the same
JSONL format (`image`, `words`, `bboxes` on the 0–1000 scale, BIO `labels`
such as `B-total_amount`, optional `doc_type`) and pass both files:
`--data data/synthetic/dataset.jsonl data/real/dataset.jsonl`. Unknown labels
are rejected rather than silently trained as `O`.

**Limitations:** Tesseract cannot read handwriting, so handwritten bills
(e.g. a hand-filled bill book) yield little usable text; their values must be
entered in review, or an OCR engine with handwriting support must replace
Tesseract. `microsoft/layoutlmv3-base` is licensed CC BY-NC-SA 4.0
(non-commercial); commercial use needs a different base model.

## API overview

Base URL: `http://localhost:8000/api/v1`

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/documents/process` | Upload one or many files (`files` multipart field) |
| `GET` | `/documents` | Paginated list; filters: `status`, `document_type`, `search` |
| `GET` | `/documents/{doc_id}` | Fields, latest validation, and full validation history |
| `PATCH` | `/documents/{doc_id}/review` | Apply human edits and re-run validation |
| `PATCH` | `/documents/{doc_id}/type` | Correct/confirm the document type and re-run validation |
| `GET` | `/search?q=` | Context search by meaning, word, amount or date (`limit`, `status`, `document_type`) |
| `GET` | `/export/csv` | Download verified documents as CSV |
| `GET` | `/export/excel` | Download verified documents as XLSX |
| `GET` | `/metrics` | Operational and business-value metrics |
| `GET` | `/health` | Database/model readiness |

Interactive docs: `http://localhost:8000/docs`.

### Process a document

```bash
curl -X POST http://localhost:8000/api/v1/documents/process \
  -F "files=@invoice.pdf"
```

The response is always a batch shape. Each document includes status, document
type, extracted fields with confidences and boxes, validation issues, and
latency:

```json
{
  "documents": [
    {
      "id": "8a4f...",
      "original_filename": "invoice.pdf",
      "status": "NEEDS_REVIEW",
      "document_type": "INVOICE",
      "classification_confidence": 0.91,
      "processing_time_ms": 1842,
      "fields": [
        {
          "field_name": "total_amount",
          "value": "$1,240.00",
          "confidence": 0.93,
          "bbox": [612, 740, 910, 776],
          "page": 1,
          "source": "HEURISTIC"
        }
      ],
      "validation": {
        "status": "NEEDS_REVIEW",
        "is_valid": false,
        "errors": ["Field 'tax_amount' confidence 0.620 is below ..."],
        "warnings": [],
        "rules": []
      }
    }
  ],
  "processed_count": 1,
  "failed_count": 0,
  "total_processing_time_ms": 1910
}
```

### Human review

```bash
curl -X PATCH http://localhost:8000/api/v1/documents/<DOC_ID>/review \
  -H "Content-Type: application/json" \
  -d '{
    "fields": [
      {"field_name": "tax_amount", "value": "120.00"},
      {"field_name": "total_amount", "value": "1240.00"},
      {"field_name": "date", "value": "2026-05-14"}
    ],
    "reviewer": "jane.doe",
    "review_notes": "Verified against the vendor portal"
  }'
```

Unknown field names are rejected. Submitting an empty value removes the field.
Human values default to `confidence: 1.0` and `source: HUMAN`. Rules are re-run;
the document becomes `VERIFIED` only when every rule passes. Submitting a review
also confirms the displayed document type. Optionally include `document_type`
to correct a misclassification before revalidation, or call
`PATCH /documents/{doc_id}/type` with `{"document_type": "INVOICE"}` first to
swap in that type's schema fields for review.

### Context search

`GET /api/v1/search?q=electrical` ranks documents by their best-matching line
among extracted fields, file name, document type and OCR text:

- **Word match** – every query word, with prefix and typo tolerance
  (`electric`, `electricl` → *Electrical*; `albrt` → OCR-glued *ALBERTSORT*).
- **Amount / date match** – `1960`, `Rs 412.5`, `12/01/2027`, `january 2027`
  are compared with parsed field values (dates are also indexed as words, so
  month names work).
- **Related** – meaning-based matches from the `all-MiniLM-L6-v2` sentence
  embedding model (Apache-2.0, ~90 MB, downloaded on first start, runs on CPU):
  `wiring` finds *Electrical Accessories*, `medicine` a pharmacy bill. A line
  counts as related only if its similarity stands out from the query's
  similarity to all indexed lines, and related matches always rank below real
  word matches. Numbers and dates skip this step.

Each result includes the matched snippet, the field it came from, the match
type and key field values. Embeddings are cached per document in the
`search_index` table and rebuilt automatically when a document's text or
fields change (e.g. after review). Set `ENABLE_SEMANTIC_SEARCH=false` to use
word, amount and date matching only.

### Metrics

```bash
curl http://localhost:8000/api/v1/metrics
```

Returns document counts, with `auto_verified_count` (no human involved) kept
separate from `human_verified_count`. `straight_through_processing_rate` counts
only auto-verified documents. `ai_field_accuracy` is the share of reviewed,
verified field values the pipeline had already extracted correctly (each
field's original machine output is stored in `machine_value`).
`avg_field_confidence` covers machine output only, and `fields_by_source` shows
how many values came from `LAYOUTLM`, `ENSEMBLE` (model and heuristics agree)
or `HEURISTIC`. Estimated time saved credits a full manual entry for
auto-verified documents and, for reviewed documents, only the fraction of
fields the AI got right.

## Storage and security notes

- Uploaded sources and processed page PNGs are served under `/files/...` for
  preview. This API intentionally has no authentication layer; put it behind an
  authenticated reverse proxy and object storage for production deployments.
- CSV/XLSX exports protect against spreadsheet formula injection by prefixing
  cells that begin with `=`, `+`, `-`, or `@`.
- Uploaded PDFs are checked for a `%PDF-` signature; images are validated during
  OpenCV decoding. Corrupt files produce a `FAILED` document with a clear error
  instead of crashing the batch.
- SQLite is configured with foreign keys, WAL journaling, and a busy timeout.
  For high concurrency, point `DATABASE_URL` at PostgreSQL and add `psycopg`.
- On startup, documents left in `PROCESSING` by a restarted process are marked
  `FAILED` so they can be retried.

## Local development commands

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

For CPU-only PyTorch (much smaller download), install torch first:

```bash
pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.4,<3.0"
pip install -r requirements.txt
```

If Tesseract or Poppler is installed in a non-standard location, set
`TESSERACT_CMD` or `POPPLER_PATH` in `.env`.

## Running tests

```bash
cd backend
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
ruff check app tests
```

Tests use an isolated temporary SQLite database and storage directory. The
end-to-end API tests are skipped automatically when Tesseract is unavailable.

