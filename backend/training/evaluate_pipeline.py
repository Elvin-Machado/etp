"""Evaluate the end-to-end pipeline against labelled documents.

Runs ``app.pipeline.runner.run_pipeline`` (preprocess -> OCR -> classify ->
extract -> validate) on every page of a JSONL dataset that carries ground
truth ``fields`` and ``doc_type`` (as written by ``generate_synthetic.py``),
then reports:

* document-type accuracy,
* per-field and overall field accuracy,
* auto-verification rate, and
* auto-verification precision: of the documents the system marked VERIFIED
  without a human, the share whose fields are *all* correct. This is the
  number that matters for trusting straight-through processing.

Compare heuristics-only against the fine-tuned models::

    python training/evaluate_pipeline.py --data data/synthetic_test/dataset.jsonl --mode heuristics
    python training/evaluate_pipeline.py --data data/synthetic_test/dataset.jsonl --mode model
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--mode", choices=("heuristics", "model"), default="model")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--json", type=Path, default=None, help="write the summary as JSON"
    )
    args = parser.parse_args()

    if args.mode == "heuristics":
        os.environ["ENABLE_LAYOUTLM"] = "false"
        os.environ["ENABLE_LAYOUTLM_CLASSIFIER"] = "false"
    logging.basicConfig(level=logging.WARNING)

    from app.config import get_settings
    from app.enums import DocumentStatus
    from app.pipeline.extractor import values_agree
    from app.pipeline.runner import run_pipeline

    settings = get_settings()
    records = [
        json.loads(line)
        for line in args.data.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if args.limit:
        records = records[: args.limit]

    type_correct = 0
    field_total: dict[str, int] = defaultdict(int)
    field_correct: dict[str, int] = defaultdict(int)
    auto_verified = auto_verified_correct = 0
    model_used = 0
    errors: list[str] = []
    for record in records:
        image = args.data.parent / record["image"]
        with tempfile.TemporaryDirectory() as tmp:
            try:
                result = run_pipeline(
                    image, Path(tmp), original_filename="upload.png", settings=settings
                )
            except Exception as exc:  # noqa: BLE001 - count as all-wrong
                errors.append(f"{record['id']}: {exc}")
                for name in record["fields"]:
                    field_total[name] += 1
                continue
        type_ok = result.document_type.value == record["doc_type"]
        type_correct += int(type_ok)
        model_used += int(result.model_used)
        predicted = {name: item.value for name, item in result.fields.fields.items()}
        all_ok = type_ok
        for name, truth in record["fields"].items():
            field_total[name] += 1
            ok = type_ok and values_agree(name, predicted.get(name, ""), truth)
            field_correct[name] += int(ok)
            all_ok = all_ok and ok
        if result.validation.status == DocumentStatus.VERIFIED:
            auto_verified += 1
            auto_verified_correct += int(all_ok)

    total = len(records)
    total_fields = sum(field_total.values())
    summary = {
        "mode": args.mode,
        "documents": total,
        "pipeline_errors": len(errors),
        "document_type_accuracy": round(type_correct / total, 4) if total else 0.0,
        "field_accuracy": round(sum(field_correct.values()) / total_fields, 4)
        if total_fields
        else 0.0,
        "per_field_accuracy": {
            name: round(field_correct[name] / field_total[name], 4)
            for name in sorted(field_total)
        },
        "auto_verified_rate": round(auto_verified / total, 4) if total else 0.0,
        "auto_verified_precision": round(auto_verified_correct / auto_verified, 4)
        if auto_verified
        else None,
        "documents_using_model": model_used,
    }
    print(json.dumps(summary, indent=2))
    if errors:
        print("errors:", *errors[:10], sep="\n  ")
    if args.json:
        args.json.write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
