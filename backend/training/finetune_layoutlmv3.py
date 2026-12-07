"""Fine-tune LayoutLMv3 for the IDP backend.

Two tasks share this script:

* ``--task extract`` (default): BIO token classification for the fields the
  backend consumes (``invoice_number``, ``vendor_name``, ``customer_name``,
  ``date``, ``subtotal``, ``tax_amount``, ``total_amount``, ``id_number``).
  Saved to ``models/layoutlmv3-idp`` and loaded by
  ``app.pipeline.extractor``.
* ``--task classify``: document-type sequence classification (INVOICE,
  RECEIPT, APPLICATION_FORM, IDENTITY_DOC). Saved to
  ``models/layoutlmv3-idp-cls`` and loaded by ``app.pipeline.classifier``.

Training data is JSONL, one record per page::

    {"image": "images/000001.png", "words": [...], "bboxes": [[x0,y0,x1,y1], ...],
     "labels": ["O", "B-invoice_number", ...], "doc_type": "INVOICE"}

``bboxes`` are on LayoutLMv3's 0-1000 scale. Image paths are resolved relative
to the JSONL file. ``training/generate_synthetic.py`` produces this format from
the real preprocessing + OCR pipeline; hand-labelled real documents in the same
format can be passed alongside it (repeat ``--data``), which is the best way to
adapt the model to your own document population.

Labels are validated strictly: a tag that does not map to a backend field
raises an error instead of being silently trained as ``O``.

Example::

    python training/finetune_layoutlmv3.py --data data/synthetic/dataset.jsonl \\
        --task extract --epochs 6
    python training/finetune_layoutlmv3.py --data data/synthetic/dataset.jsonl \\
        --task classify --epochs 3
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
from PIL import Image
from seqeval.metrics import (
    classification_report,
    f1_score,
    precision_score,
    recall_score,
)
from torch.optim import AdamW
from torch.utils.data import DataLoader, Dataset
from transformers import (
    LayoutLMv3ForSequenceClassification,
    LayoutLMv3ForTokenClassification,
    LayoutLMv3Processor,
    get_linear_schedule_with_warmup,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings
from app.enums import EXTRACTABLE_FIELDS, DocumentType

LOGGER = logging.getLogger("finetune_layoutlmv3")
BASE_MODEL = "microsoft/layoutlmv3-base"
MAX_LENGTH = 512

LABELS: tuple[str, ...] = ("O",) + tuple(
    f"{prefix}-{name}" for name in EXTRACTABLE_FIELDS for prefix in ("B", "I")
)
LABEL_TO_ID: dict[str, int] = {label: index for index, label in enumerate(LABELS)}
ID_TO_LABEL: dict[int, str] = dict(enumerate(LABELS))
DOC_TYPES: tuple[str, ...] = tuple(kind.value for kind in DocumentType)

#: Accepted alternative spellings of backend field names.
FIELD_ALIASES: dict[str, str] = {
    "invoice_no": "invoice_number",
    "invoice_num": "invoice_number",
    "vendor": "vendor_name",
    "seller": "vendor_name",
    "company": "vendor_name",
    "tax": "tax_amount",
    "total": "total_amount",
    "id_no": "id_number",
    "applicant_name": "customer_name",
    "customer": "customer_name",
    "name": "customer_name",
}


def normalise_label(raw: str | int, label_names: Sequence[str] | None = None) -> str:
    """Map a dataset tag to a canonical BIO label or raise ``ValueError``."""

    if isinstance(raw, int):
        if label_names is None or not 0 <= raw < len(label_names):
            raise ValueError(f"Integer label {raw} has no label_names entry")
        raw = label_names[raw]
    text = str(raw).strip()
    if text.upper() in {"O", "OTHER", ""}:
        return "O"
    if len(text) < 3 or text[1] not in "-_" or text[0].upper() not in "BI":
        raise ValueError(f"Label {raw!r} is not a BIO tag such as 'B-total_amount'")
    prefix = text[0].upper()
    name = text[2:].strip().lower().replace(" ", "_").replace("-", "_")
    name = FIELD_ALIASES.get(name, name)
    if name not in EXTRACTABLE_FIELDS:
        raise ValueError(
            f"Label {raw!r} refers to unknown field {name!r}; "
            f"expected one of {', '.join(EXTRACTABLE_FIELDS)}"
        )
    return f"{prefix}-{name}"


@dataclass(slots=True)
class Page:
    image_path: Path
    words: list[str]
    boxes: list[list[int]]
    labels: list[str]
    doc_type: str | None


def _clamp_box(box: Sequence[float]) -> list[int]:
    if len(box) != 4:
        raise ValueError(f"Bounding box must have four values: {box!r}")
    x0, y0, x1, y1 = (max(0, min(1000, int(round(float(v))))) for v in box)
    return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]


def load_pages(paths: Sequence[Path]) -> list[Page]:
    pages: list[Page] = []
    for path in paths:
        base = path.parent
        with path.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                record = json.loads(line)
                words = [str(word) for word in record["words"]]
                boxes = record.get("bboxes", record.get("boxes"))
                tags = record.get("labels", record.get("ner_tags"))
                if boxes is None or tags is None:
                    raise ValueError(f"{path}:{line_number}: missing bboxes or labels")
                if not len(words) == len(boxes) == len(tags):
                    raise ValueError(
                        f"{path}:{line_number}: words/boxes/labels differ in length"
                    )
                try:
                    labels = [
                        normalise_label(tag, record.get("label_names")) for tag in tags
                    ]
                except ValueError as exc:
                    raise ValueError(f"{path}:{line_number}: {exc}") from exc
                image_path = Path(record.get("image") or record["image_path"])
                if not image_path.is_absolute():
                    image_path = base / image_path
                doc_type = record.get("doc_type")
                if doc_type is not None and doc_type not in DOC_TYPES:
                    raise ValueError(
                        f"{path}:{line_number}: unknown doc_type {doc_type!r}"
                    )
                pages.append(
                    Page(
                        image_path=image_path,
                        words=words,
                        boxes=[_clamp_box(box) for box in boxes],
                        labels=labels,
                        doc_type=doc_type,
                    )
                )
    return pages


def word_windows(count: int, size: int, stride: int) -> list[tuple[int, int]]:
    """Same windowing as ``DocumentExtractor._word_windows`` at inference."""

    if count <= size:
        return [(0, count)]
    windows = []
    start = 0
    while True:
        end = min(count, start + size)
        windows.append((start, end))
        if end >= count:
            return windows
        start += stride


class TokenDataset(Dataset):
    def __init__(
        self, pages: list[Page], processor: LayoutLMv3Processor, size: int, stride: int
    ) -> None:
        self.pages = pages
        self.processor = processor
        self.items = [
            (index, start, end)
            for index, page in enumerate(pages)
            if page.words
            for start, end in word_windows(len(page.words), size, stride)
        ]

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, idx: int) -> dict[str, torch.Tensor]:
        page_index, start, end = self.items[idx]
        page = self.pages[page_index]
        with Image.open(page.image_path) as opened:
            image = opened.convert("RGB")
            encoding = self.processor(
                images=image,
                text=page.words[start:end],
                boxes=page.boxes[start:end],
                truncation=True,
                padding="max_length",
                max_length=MAX_LENGTH,
                return_tensors="pt",
            )
        word_ids = encoding.word_ids()
        labels: list[int] = []
        previous: int | None = None
        for word_id in word_ids:
            if word_id is None or word_id == previous:
                labels.append(-100)  # special/padding or a continuation sub-token
            else:
                labels.append(LABEL_TO_ID[page.labels[start + word_id]])
            previous = word_id
        item = {key: value.squeeze(0) for key, value in encoding.items()}
        item["labels"] = torch.tensor(labels, dtype=torch.long)
        return item


class ClassifyDataset(Dataset):
    def __init__(
        self, pages: list[Page], processor: LayoutLMv3Processor, size: int
    ) -> None:
        self.pages = [page for page in pages if page.doc_type and page.words]
        self.processor = processor
        self.size = size

    def __len__(self) -> int:
        return len(self.pages)

    def __getitem__(self, idx: int) -> dict[str, torch.Tensor]:
        page = self.pages[idx]
        with Image.open(page.image_path) as opened:
            image = opened.convert("RGB")
            encoding = self.processor(
                images=image,
                text=page.words[: self.size],
                boxes=page.boxes[: self.size],
                truncation=True,
                padding="max_length",
                max_length=MAX_LENGTH,
                return_tensors="pt",
            )
        item = {key: value.squeeze(0) for key, value in encoding.items()}
        item["labels"] = torch.tensor(
            DOC_TYPES.index(page.doc_type or ""), dtype=torch.long
        )
        return item


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def evaluate_tokens(model, loader, device) -> dict[str, Any]:
    model.eval()
    predictions: list[list[str]] = []
    references: list[list[str]] = []
    with torch.no_grad():
        for batch in loader:
            batch = {key: value.to(device) for key, value in batch.items()}
            with torch.autocast(device_type=device.type, enabled=device.type == "cuda"):
                logits = model(**batch).logits
            predicted = logits.argmax(-1).cpu().tolist()
            gold = batch["labels"].cpu().tolist()
            for pred_row, gold_row in zip(predicted, gold, strict=True):
                pairs = [
                    (ID_TO_LABEL[p], ID_TO_LABEL[g])
                    for p, g in zip(pred_row, gold_row, strict=True)
                    if g != -100
                ]
                predictions.append([p for p, _ in pairs])
                references.append([g for _, g in pairs])
    return {
        "precision": float(precision_score(references, predictions, zero_division=0)),
        "recall": float(recall_score(references, predictions, zero_division=0)),
        "f1": float(f1_score(references, predictions, zero_division=0)),
        "report": classification_report(
            references, predictions, zero_division=0, digits=3
        ),
    }


def evaluate_classes(model, loader, device) -> dict[str, Any]:
    model.eval()
    correct = total = 0
    confusion: Counter[tuple[str, str]] = Counter()
    with torch.no_grad():
        for batch in loader:
            batch = {key: value.to(device) for key, value in batch.items()}
            with torch.autocast(device_type=device.type, enabled=device.type == "cuda"):
                logits = model(**batch).logits
            predicted = logits.argmax(-1).cpu().tolist()
            gold = batch["labels"].cpu().tolist()
            for p, g in zip(predicted, gold, strict=True):
                correct += int(p == g)
                total += 1
                confusion[(DOC_TYPES[g], DOC_TYPES[p])] += 1
    accuracy = correct / total if total else 0.0
    return {
        "accuracy": accuracy,
        "f1": accuracy,
        "confusion": {f"{g}->{p}": n for (g, p), n in sorted(confusion.items())},
    }


def train(args: argparse.Namespace) -> None:
    set_seed(args.seed)
    settings = get_settings()
    window, stride = settings.layoutlm_window_words, settings.layoutlm_window_stride
    pages = load_pages(args.data)
    if args.val:
        val_pages = load_pages(args.val)
        train_pages = pages
    else:
        random.Random(args.seed).shuffle(pages)
        cut = max(1, int(len(pages) * args.val_fraction))
        val_pages, train_pages = pages[:cut], pages[cut:]
    LOGGER.info("pages: train=%d val=%d", len(train_pages), len(val_pages))

    processor = LayoutLMv3Processor.from_pretrained(args.base_model, apply_ocr=False)
    device = torch.device(
        "cuda" if torch.cuda.is_available() and not args.cpu else "cpu"
    )

    if args.task == "extract":
        train_set = TokenDataset(train_pages, processor, window, stride)
        val_set = TokenDataset(val_pages, processor, window, stride)
        label_counts = Counter(
            label for page in train_pages for label in page.labels if label != "O"
        )
        LOGGER.info(
            "entity labels in training data: %s", dict(sorted(label_counts.items()))
        )
        model = LayoutLMv3ForTokenClassification.from_pretrained(
            args.base_model,
            num_labels=len(LABELS),
            id2label=ID_TO_LABEL,
            label2id=LABEL_TO_ID,
        )
        evaluate = evaluate_tokens
        output_dir = args.output_dir or BACKEND_DIR / "models" / "layoutlmv3-idp"
    else:
        train_set = ClassifyDataset(train_pages, processor, window)
        val_set = ClassifyDataset(val_pages, processor, window)
        model = LayoutLMv3ForSequenceClassification.from_pretrained(
            args.base_model,
            num_labels=len(DOC_TYPES),
            id2label=dict(enumerate(DOC_TYPES)),
            label2id={name: index for index, name in enumerate(DOC_TYPES)},
        )
        evaluate = evaluate_classes
        output_dir = args.output_dir or BACKEND_DIR / "models" / "layoutlmv3-idp-cls"
    LOGGER.info("examples: train=%d val=%d", len(train_set), len(val_set))
    if not len(train_set):
        raise SystemExit("No training examples")

    model.to(device)
    loader_kwargs = {"num_workers": args.workers, "pin_memory": device.type == "cuda"}
    train_loader = DataLoader(
        train_set, batch_size=args.batch_size, shuffle=True, **loader_kwargs
    )
    val_loader = DataLoader(
        val_set, batch_size=args.batch_size, shuffle=False, **loader_kwargs
    )
    optimizer = AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    steps_per_epoch = max(1, len(train_loader) // args.grad_accum)
    total_steps = steps_per_epoch * args.epochs
    scheduler = get_linear_schedule_with_warmup(
        optimizer, int(total_steps * 0.1), total_steps
    )
    scaler = torch.amp.GradScaler(enabled=device.type == "cuda")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    best = -1.0
    history: list[dict[str, Any]] = []
    for epoch in range(1, args.epochs + 1):
        model.train()
        started = time.time()
        running = 0.0
        optimizer.zero_grad(set_to_none=True)
        for step, batch in enumerate(train_loader, start=1):
            batch = {
                key: value.to(device, non_blocking=True) for key, value in batch.items()
            }
            with torch.autocast(device_type=device.type, enabled=device.type == "cuda"):
                loss = model(**batch).loss / args.grad_accum
            scaler.scale(loss).backward()
            running += float(loss.item()) * args.grad_accum
            if step % args.grad_accum == 0 or step == len(train_loader):
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                scaler.step(optimizer)
                scaler.update()
                optimizer.zero_grad(set_to_none=True)
                scheduler.step()
            if step % 100 == 0:
                LOGGER.info(
                    "epoch %d step %d/%d loss %.4f",
                    epoch,
                    step,
                    len(train_loader),
                    running / step,
                )
        metrics = evaluate(model, val_loader, device)
        summary = {k: v for k, v in metrics.items() if k != "report"}
        summary.update(
            epoch=epoch,
            loss=running / max(1, len(train_loader)),
            seconds=round(time.time() - started, 1),
        )
        history.append(summary)
        LOGGER.info("epoch %d done: %s", epoch, json.dumps(summary))
        if "report" in metrics:
            LOGGER.info("\n%s", metrics["report"])
        if metrics["f1"] > best:
            best = metrics["f1"]
            model.save_pretrained(output_dir)
            processor.save_pretrained(output_dir)
            LOGGER.info("saved best checkpoint (f1=%.4f) to %s", best, output_dir)
            (output_dir / "training_metrics.json").write_text(
                json.dumps(
                    {
                        "task": args.task,
                        "base_model": args.base_model,
                        "best_epoch": epoch,
                        "best_f1": best,
                        "validation": {k: v for k, v in metrics.items()},
                        "history": history,
                        "train_pages": len(train_pages),
                        "val_pages": len(val_pages),
                        "data": [str(p) for p in args.data],
                    },
                    indent=2,
                )
            )
    LOGGER.info("finished; best validation f1 %.4f", best)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--data", type=Path, nargs="+", required=True, help="training JSONL file(s)"
    )
    parser.add_argument(
        "--val", type=Path, nargs="+", default=None, help="validation JSONL file(s)"
    )
    parser.add_argument("--val-fraction", type=float, default=0.1)
    parser.add_argument("--task", choices=("extract", "classify"), default="extract")
    parser.add_argument("--base-model", default=BASE_MODEL)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--epochs", type=int, default=6)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--lr", type=float, default=4e-5)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cpu", action="store_true", help="force CPU training")
    args = parser.parse_args()
    if args.epochs < 1 or args.batch_size < 1 or args.lr <= 0:
        parser.error("epochs and batch-size must be positive and lr must be > 0")
    return args


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    train(parse_args())


if __name__ == "__main__":
    main()
