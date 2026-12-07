"""Document type classification.

Two signals are combined:

* Explainable keyword cues: each matched cue contributes a weight to a
  document type; scores are normalised with a temperature-scaled softmax.
* An optional fine-tuned LayoutLMv3 sequence classifier (text + layout +
  page image) loaded from CLASSIFIER_CHECKPOINT_PATH.

When both are available their probabilities are ensembled and disagreement
lowers the confidence so the document is routed to human review.
"""

from __future__ import annotations

import logging
import math
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

from app.config import Settings, get_settings
from app.enums import DocumentType
from app.pipeline.ocr_engine import DocumentOCR

logger = logging.getLogger(__name__)

_CUE_SPEC: dict[DocumentType, list[tuple[str, float, str]]] = {
    DocumentType.INVOICE: [
        (r"\btax\s+invoice\b", 4.5, "tax invoice"),
        (r"\binvoice\b", 3.0, "invoice"),
        (r"\binvoice\s*(?:no|number|#|num)\b", 3.0, "invoice number"),
        (r"\bbill\s*to\b", 2.5, "bill to"),
        (r"\bship\s*to\b", 1.5, "ship to"),
        (r"\bsub[\s-]*total\b", 2.5, "subtotal"),
        (r"\bpurchase\s+order\b", 2.0, "purchase order"),
        (r"\bamount\s+due\b", 2.0, "amount due"),
        (r"\bdue\s+date\b", 1.5, "due date"),
        (r"\bremit(?:tance)?\s+to\b", 1.5, "remittance"),
        (r"\bterms\s*(?:and|&)\s*conditions\b", 0.75, "terms"),
        (r"\bvat\s*(?:no|number|reg)\b", 1.25, "vat number"),
    ],
    DocumentType.RECEIPT: [
        (r"\bcash\s+receipt\b", 5.0, "cash receipt"),
        (r"\bsales\s+receipt\b", 5.0, "sales receipt"),
        (r"\breceipt\b", 4.0, "receipt"),
        (
            r"\bthank\s+you\s+for\s+(?:your\s+)?(?:purchase|shopping)\b",
            2.5,
            "thank you",
        ),
        (r"\bchange\s+due\b", 2.5, "change due"),
        (r"\bcashier\b", 2.0, "cashier"),
        (r"\bcard\s+ending\b", 1.5, "card ending"),
        (r"\bauth(?:orisation|orization)?\s+code\b", 1.5, "auth code"),
        (r"\btable\s*(?:no|number)\b", 1.0, "table number"),
        (r"\border\s*(?:no|number|#)\b", 1.0, "order number"),
        (r"\bvat\s+included\b", 1.0, "vat included"),
    ],
    DocumentType.APPLICATION_FORM: [
        (r"\bapplication\s+form\b", 5.0, "application form"),
        (r"\bapplication\s+(?:for|no|number)\b", 3.0, "application"),
        (r"\bapplicant\b", 3.0, "applicant"),
        (r"\bplease\s+(?:print|complete|fill)\b", 2.0, "please complete"),
        (r"\boffice\s+use\s+only\b", 2.5, "office use only"),
        (r"\bdeclaration\b", 2.0, "declaration"),
        (r"\bsignature\b", 1.25, "signature"),
        (r"\bposition\s+applied\b", 2.5, "position applied"),
        (r"\bemployment\s+history\b", 2.0, "employment history"),
        (r"\bform\s*(?:no|number|ref)\b", 1.5, "form number"),
        (r"\bdate\s+of\s+birth\b", 1.25, "date of birth"),
        (r"\bplace\s+of\s+birth\b", 1.25, "place of birth"),
        (r"\bfor\s+official\s+use\b", 1.0, "official use"),
    ],
    DocumentType.IDENTITY_DOC: [
        (r"\bpassport\b", 4.5, "passport"),
        (r"\bdriv(?:er'?s|ing)\s+licen[cs]e\b", 5.0, "driving licence"),
        (r"\bidentity\s+card\b", 4.5, "identity card"),
        (r"\bidentification\s+card\b", 4.5, "identification card"),
        (r"\bnational\s+id\b", 4.0, "national id"),
        (r"\bdate\s+of\s+birth\b", 2.0, "date of birth"),
        (r"\bnationality\b", 2.5, "nationality"),
        (r"\bplace\s+of\s+birth\b", 1.5, "place of birth"),
        (r"\bexpiry\s+date\b", 2.0, "expiry date"),
        (r"\bdate\s+of\s+issue\b", 1.5, "date of issue"),
        (r"\bauthority\b", 1.0, "authority"),
        (r"\bsurname\b", 2.0, "surname"),
        (r"\bgiven\s+names?\b", 2.0, "given names"),
        (r"\bsex\b", 0.75, "sex"),
        (r"\bmrz\b", 2.0, "MRZ"),
        (r"\bpersonal\s+(?:no|number)\b", 1.5, "personal number"),
    ],
}

_COMPILED_CUES: dict[DocumentType, list[tuple[re.Pattern[str], float, str]]] = {
    document_type: [
        (re.compile(pattern, flags=re.IGNORECASE), weight, label)
        for pattern, weight, label in cues
    ]
    for document_type, cues in _CUE_SPEC.items()
}

_FILENAME_HINTS: dict[DocumentType, tuple[str, ...]] = {
    DocumentType.INVOICE: ("invoice", "inv_", "inv-", "bill"),
    DocumentType.RECEIPT: ("receipt", "rcpt", "till"),
    DocumentType.APPLICATION_FORM: ("application", "app_form", "form"),
    DocumentType.IDENTITY_DOC: (
        "passport",
        "licence",
        "license",
        "id_card",
        "identity",
    ),
}

_TEMPERATURE = 2.0
#: Weight of the LayoutLMv3 classifier in the ensemble (keywords get the rest).
MODEL_WEIGHT = 0.6
#: Confidence multiplier when the model and keyword cues pick different types.
CLASSIFIER_DISAGREEMENT_PENALTY = 0.75


@dataclass(slots=True)
class ClassificationResult:
    document_type: DocumentType
    confidence: float
    scores: dict[str, float] = field(default_factory=dict)
    matched_cues: list[str] = field(default_factory=list)
    method: str = "keywords"
    model_probabilities: dict[str, float] | None = None

    @property
    def document_type_value(self) -> str:
        return self.document_type.value


def _normalise_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _keyword_scores(
    text: str, filename: str | None
) -> tuple[dict[DocumentType, float], dict[DocumentType, list[tuple[float, str]]]]:
    normalised = _normalise_text(text)
    scores: dict[DocumentType, float] = {kind: 0.0 for kind in DocumentType}
    matched: dict[DocumentType, list[tuple[float, str]]] = {
        kind: [] for kind in DocumentType
    }

    for document_type, cues in _COMPILED_CUES.items():
        for pattern, weight, label in cues:
            if pattern.search(normalised):
                scores[document_type] += weight
                matched[document_type].append((weight, label))

    if filename:
        haystack = filename.lower()
        for document_type, hints in _FILENAME_HINTS.items():
            for hint in hints:
                if hint in haystack:
                    scores[document_type] += 1.25
                    matched[document_type].append((1.25, f"filename:{hint}"))
                    break

    # A small structural signal: documents containing several monetary values
    # and total-style vocabulary are more likely commercial documents.
    money_matches = len(
        re.findall(r"(?:[$€£¥₹]\s*)?\b\d{1,3}(?:,\d{3})*(?:\.\d{2})\b", normalised)
    )
    if money_matches >= 2:
        for document_type in (DocumentType.INVOICE, DocumentType.RECEIPT):
            scores[document_type] += min(2.0, 0.35 * money_matches)
    return scores, matched


def classify_keywords(
    text: str,
    *,
    filename: str | None = None,
) -> ClassificationResult:
    """Classify OCR text using weighted keyword cues only."""

    scores, matched = _keyword_scores(text, filename)
    best_type = max(DocumentType, key=lambda kind: (scores[kind], kind.value))
    best_score = scores[best_type]
    if best_score <= 0.0:
        # No usable cues: choose the most permissive schema at low confidence.
        return ClassificationResult(
            document_type=DocumentType.APPLICATION_FORM,
            confidence=0.20,
            scores={kind.value: 0.0 for kind in DocumentType},
            matched_cues=[],
        )

    exponentials = {
        kind: math.exp(scores[kind] / _TEMPERATURE) for kind in DocumentType
    }
    denominator = sum(exponentials.values())
    probabilities = {kind: exponentials[kind] / denominator for kind in DocumentType}
    raw_confidence = probabilities[best_type]
    evidence_factor = 0.60 + 0.40 * min(1.0, best_score / 6.0)
    confidence = max(0.20, min(0.99, raw_confidence * evidence_factor))

    cue_list = [
        label for weight, label in sorted(matched[best_type], key=lambda item: -item[0])
    ]
    return ClassificationResult(
        document_type=best_type,
        confidence=round(confidence, 4),
        scores={kind.value: round(scores[kind], 3) for kind in DocumentType},
        matched_cues=cue_list[:12],
    )


def ensemble(
    keyword: ClassificationResult, model_probabilities: dict[str, float]
) -> ClassificationResult:
    """Combine keyword evidence with LayoutLMv3 class probabilities."""

    model_probs = {
        kind: float(model_probabilities.get(kind.value, 0.0)) for kind in DocumentType
    }
    model_best = max(DocumentType, key=lambda kind: model_probs[kind])
    rounded_model = {kind.value: round(prob, 4) for kind, prob in model_probs.items()}

    if not keyword.matched_cues:
        # No keyword evidence at all: rely on the model, slightly discounted
        # because nothing corroborates it.
        return ClassificationResult(
            document_type=model_best,
            confidence=round(max(0.2, min(0.99, model_probs[model_best] * 0.9)), 4),
            scores=keyword.scores,
            matched_cues=[],
            method="layoutlmv3",
            model_probabilities=rounded_model,
        )

    # The keyword "probability" for each class: its confidence for the chosen
    # class and an even split of the remainder for the others.
    others = len(DocumentType) - 1
    keyword_probs = {
        kind: (
            keyword.confidence
            if kind == keyword.document_type
            else (1.0 - keyword.confidence) / others
        )
        for kind in DocumentType
    }
    combined = {
        kind: MODEL_WEIGHT * model_probs[kind]
        + (1.0 - MODEL_WEIGHT) * keyword_probs[kind]
        for kind in DocumentType
    }
    best = max(DocumentType, key=lambda kind: combined[kind])
    confidence = combined[best]
    if model_best != keyword.document_type:
        confidence *= CLASSIFIER_DISAGREEMENT_PENALTY
    return ClassificationResult(
        document_type=best,
        confidence=round(max(0.2, min(0.99, confidence)), 4),
        scores=keyword.scores,
        matched_cues=keyword.matched_cues if best == keyword.document_type else [],
        method="layoutlmv3+keywords",
        model_probabilities=rounded_model,
    )


class LayoutLMDocumentClassifier:
    """Lazy LayoutLMv3 sequence classifier for the document type."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._model = None
        self._processor = None
        self._device = "cpu"
        self._load_attempted = False
        self.load_error: str | None = None
        self._lock = threading.Lock()

    @property
    def model_loaded(self) -> bool:
        return self._model is not None and self._processor is not None

    def load(self) -> bool:
        """Load the checkpoint now (idempotent); return True when ready."""

        return self._ensure_model()

    def checkpoint_available(self) -> bool:
        path = Path(self.settings.classifier_checkpoint_path)
        return path.is_dir() and (path / "config.json").is_file()

    def _ensure_model(self) -> bool:
        if self.model_loaded:
            return True
        if not self.settings.enable_layoutlm_classifier:
            self.load_error = "LayoutLMv3 classifier disabled by configuration"
            return False
        if not self.checkpoint_available():
            self.load_error = (
                "Classifier checkpoint not found at "
                f"{self.settings.classifier_checkpoint_path}"
            )
            return False
        with self._lock:
            if self.model_loaded:
                return True
            if self._load_attempted:
                return False
            self._load_attempted = True
            try:
                import torch
                from transformers import (
                    LayoutLMv3ForSequenceClassification,
                    LayoutLMv3Processor,
                )

                path = str(self.settings.classifier_checkpoint_path)
                processor = LayoutLMv3Processor.from_pretrained(path, apply_ocr=False)
                model = LayoutLMv3ForSequenceClassification.from_pretrained(path)
                labels = {str(label) for label in model.config.id2label.values()}
                expected = {kind.value for kind in DocumentType}
                if not labels <= expected:
                    raise ValueError(
                        f"classifier labels {sorted(labels)} are not document types"
                    )
                device = self.settings.layoutlm_device.strip().lower()
                if device == "auto":
                    device = "cuda" if torch.cuda.is_available() else "cpu"
                if device.startswith("cuda") and not torch.cuda.is_available():
                    device = "cpu"
                model.to(device)
                model.eval()
                self._device = device
                self._model = model
                self._processor = processor
                logger.info("Loaded LayoutLMv3 classifier %s on %s", path, device)
                return True
            except Exception as exc:  # pragma: no cover - environment specific
                self._model = None
                self._processor = None
                self.load_error = f"Failed to load LayoutLMv3 classifier: {exc}"
                logger.exception(self.load_error)
                return False

    def predict(
        self, ocr: DocumentOCR, page_images: Mapping[int, Path]
    ) -> dict[str, float] | None:
        """Return class probabilities for the first page, or ``None``."""

        if not ocr.pages or not self._ensure_model():
            return None
        page = ocr.pages[0]
        image_path = page_images.get(page.page)
        if image_path is None or not page.words:
            return None
        try:
            import torch

            words = page.words[: self.settings.layoutlm_window_words]
            with Image.open(image_path) as opened:
                image = ImageOps.exif_transpose(opened).convert("RGB")
                encoding = self._processor(  # type: ignore[misc]
                    images=image,
                    text=[word.text for word in words],
                    boxes=[word.normalized_bbox for word in words],
                    return_tensors="pt",
                    truncation=True,
                    padding="max_length",
                    max_length=self.settings.layoutlm_max_length,
                )
            inputs = {
                key: value.to(self._device)
                for key, value in encoding.items()
                if hasattr(value, "to")
            }
            with self._lock, torch.no_grad():
                logits = self._model(**inputs).logits  # type: ignore[misc]
            probs = torch.softmax(logits, dim=-1)[0].cpu().tolist()
            id2label = self._model.config.id2label  # type: ignore[union-attr]
            return {str(id2label[index]): float(p) for index, p in enumerate(probs)}
        except Exception as exc:  # pragma: no cover - runtime specific
            self.load_error = f"LayoutLMv3 classifier inference failed: {exc}"
            logger.exception(self.load_error)
            return None


_CLASSIFIER: LayoutLMDocumentClassifier | None = None
_CLASSIFIER_LOCK = threading.Lock()


def get_document_classifier(
    settings: Settings | None = None,
) -> LayoutLMDocumentClassifier:
    global _CLASSIFIER
    if _CLASSIFIER is None:
        with _CLASSIFIER_LOCK:
            if _CLASSIFIER is None:
                _CLASSIFIER = LayoutLMDocumentClassifier(settings)
    return _CLASSIFIER


def reset_document_classifier() -> None:
    global _CLASSIFIER
    with _CLASSIFIER_LOCK:
        _CLASSIFIER = None


def classify_document(
    text: str,
    *,
    filename: str | None = None,
    ocr: DocumentOCR | None = None,
    page_images: Mapping[int, Path] | None = None,
    settings: Settings | None = None,
) -> ClassificationResult:
    """Classify a document into one of the four supported types.

    Keyword cues always run. When a fine-tuned LayoutLMv3 classifier is
    deployed and OCR/page images are supplied, its probabilities are
    ensembled with the keyword evidence.
    """

    result = classify_keywords(text, filename=filename)
    if ocr is not None and page_images is not None:
        probabilities = get_document_classifier(settings).predict(ocr, page_images)
        if probabilities:
            result = ensemble(result, probabilities)

    logger.info(
        "Classified as %s (confidence %.3f, method=%s, cues=%s)",
        result.document_type.value,
        result.confidence,
        result.method,
        ", ".join(result.matched_cues) or "none",
    )
    return result
