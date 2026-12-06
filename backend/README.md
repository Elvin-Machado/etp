# Intelligent Document Processing & Automation System (IDP)

Production-oriented FastAPI backend for ingesting invoices, receipts,
application forms, and identity documents. The pipeline converts PDFs/images to
clean page images, runs Tesseract OCR, classifies the document, extracts
structured fields with a fine-tuned LayoutLMv3 checkpoint (or deterministic
heuristics when weights are not deployed), validates business rules, routes
low-confidence documents to human review, and exports verified records.

## Features

- PDF/image ingestion with corruption and file-signature checks
- OpenCV preprocessing: grayscale, bilateral denoising, Hough/projection deskew,
  affine correction, adaptive binarisation, clean/binary PNG artifacts
- Tesseract word OCR with pixel and LayoutLMv3-normalised 0–1000 boxes
- Explainable classifier: `INVOICE`, `RECEIPT`, `APPLICATION_FORM`,
  `IDENTITY_DOC` with confidence and matched cues
- LayoutLMv3 token classification using `LayoutLMv3Processor(apply_ocr=False)`
  and `LayoutLMv3ForTokenClassification`; lazy loaded and thread-safe
- Regex/heuristic fallback that runs immediately without model weights
- Rule engine: mandatory fields, date formats, amount parsing, subtotal + tax =
  total within 1.0, per-field confidence ≥ 0.85
- Human-in-the-loop review endpoint that re-runs validation and promotes to
  `VERIFIED` when rules pass
- Styled XLSX and UTF-8 CSV exports of verified documents
- Metrics endpoint with review rate, average confidence/latency, and estimated
  manual hours saved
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
| `MAX_UPLOAD_SIZE_MB` | `25` | Per-file limit |
| `MANUAL_MINUTES_PER_DOCUMENT` | `6.0` | Used for estimated time saved |
| `API_V1_PREFIX` | `/api/v1` | API route prefix |
| `CORS_ORIGINS` | `*` | Comma-separated origins or wildcard |

### LayoutLMv3 checkpoint

Place a fine-tuned token-classification checkpoint in
`backend/models/layoutlmv3-idp/` with the standard Hugging Face files:

```text
models/layoutlmv3-idp/
├── config.json
├── model.safetensors (or pytorch_model.bin)
├── tokenizer.json
├── tokenizer_config.json
├── special_tokens_map.json
└── preprocessor_config.json
```

The model `id2label` must contain BIO labels for the supported fields, for
example `B-invoice_number`, `I-invoice_number`, `B-total_amount`, etc. If the
folder is missing or the labels are not IDP labels, the extractor logs the
reason and uses the heuristic mapper; the API remains fully functional.

To fine-tune the checkpoint from FUNSD or a local BIO-tagged JSON/JSONL dataset,
install the training dependencies and run:

```bash
python -m pip install -r requirements.txt
python training/finetune_layoutlmv3.py --dataset funsd --epochs 5 --batch-size 2 --lr 5e-5
```

Local records must provide `words`, normalized `bboxes` (four integers on the
0–1000 scale), `labels` containing the supported BIO tags, and an `image` or
`image_path`. The script aligns labels to the first subword piece only, reports
`seqeval` precision/recall/F1 after each epoch, and saves the best model and
processor directly to `models/layoutlmv3-idp/`.

## API overview

Base URL: `http://localhost:8000/api/v1`

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/documents/process` | Upload one or many files (`files` multipart field) |
| `GET` | `/documents` | Paginated list; filters: `status`, `document_type`, `search` |
| `GET` | `/documents/{doc_id}` | Fields, latest validation, and full validation history |
| `PATCH` | `/documents/{doc_id}/review` | Apply human edits and re-run validation |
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
the document becomes `VERIFIED` only when every rule passes. Optionally include
`document_type` to correct a misclassification before revalidation.

### Metrics

```bash
curl http://localhost:8000/api/v1/metrics
```

Returns total documents, verified/needs-review/failed counts, review rates,
average processing time, average field confidence, per-type counts, and
estimated manual minutes/hours saved.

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

