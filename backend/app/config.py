"""Application settings loaded from environment variables and ``.env``.

The defaults are intentionally useful for local development: SQLite, a local
upload directory, and heuristic extraction when no fine-tuned LayoutLMv3
checkpoint is present.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# ``backend/`` regardless of the process working directory.
BASE_DIR: Path = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime configuration for the IDP service."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Application ---------------------------------------------------
    app_name: str = "Intelligent Document Processing API"
    app_version: str = "1.0.0"
    environment: Literal["development", "staging", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"
    cors_origins: str = "*"

    # --- Persistence ---------------------------------------------------
    database_url: str = "sqlite:///./idp.db"

    # --- Storage -------------------------------------------------------
    upload_dir: Path = BASE_DIR / "uploads"
    export_dir: Path = BASE_DIR / "exports"
    max_upload_size_mb: int = Field(default=25, ge=1, le=200)
    max_batch_size: int = Field(default=20, ge=1, le=100)
    allowed_extensions: list[str] = [
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".tif",
        ".tiff",
        ".bmp",
        ".webp",
    ]

    # --- Pre-processing -------------------------------------------------
    pdf_dpi: int = Field(default=220, ge=72, le=600)
    max_pdf_pages: int = Field(default=10, ge=1, le=100)
    poppler_path: str | None = None
    deskew_max_angle: float = Field(default=15.0, ge=0.0, le=45.0)
    # Pages whose longest side is below this (in pixels) are upscaled before
    # OCR; tiny images otherwise produce unreadable text.
    min_image_dimension: int = Field(default=2000, ge=0, le=6000)

    # --- OCR ------------------------------------------------------------
    ocr_language: str = "eng"
    ocr_psm: int = Field(default=3, ge=0, le=13)
    ocr_timeout_seconds: int = Field(default=90, ge=5, le=600)
    tesseract_cmd: str | None = None

    # --- Classification / extraction ------------------------------------
    confidence_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    # How ambiguous numeric dates such as 03/12/22 are read: DMY (India, UK,
    # most of the world) or MDY (United States).
    date_order: Literal["DMY", "MDY"] = "DMY"
    heuristic_confidence_cap: float = Field(default=0.92, ge=0.0, le=1.0)

    # LayoutLMv3 inference. The pipeline falls back to deterministic
    # heuristics when disabled, unavailable, or when the checkpoint is not a
    # valid fine-tuned token-classification model.
    enable_layoutlm: bool = True
    model_checkpoint_path: Path = BASE_DIR / "models" / "layoutlmv3-idp"
    layoutlm_device: str = "auto"
    layoutlm_max_length: int = Field(default=512, ge=64, le=1024)
    layoutlm_batch_size: int = Field(default=1, ge=1, le=8)
    # Words per LayoutLMv3 window. Pages with more OCR words are processed in
    # overlapping windows so fields near the bottom (totals) are never dropped.
    layoutlm_window_words: int = Field(default=200, ge=32, le=400)
    layoutlm_window_stride: int = Field(default=150, ge=16, le=400)

    # Optional LayoutLMv3 sequence-classification checkpoint that predicts the
    # document type. Its probabilities are ensembled with the keyword cues.
    enable_layoutlm_classifier: bool = True
    classifier_checkpoint_path: Path = BASE_DIR / "models" / "layoutlmv3-idp-cls"

    # --- Search ----------------------------------------------------------
    # Meaning-based ("context") search embeds each document's lines with a
    # small sentence-embedding model. Disable to use keyword matching only.
    enable_semantic_search: bool = True
    search_model_name: str = "sentence-transformers/all-MiniLM-L6-v2"
    search_device: str = "cpu"
    search_max_candidates: int = Field(default=2000, ge=10, le=100_000)

    # --- Business metrics ------------------------------------------------
    manual_minutes_per_document: float = Field(default=6.0, ge=0.0)

    @field_validator("allowed_extensions")
    @classmethod
    def _normalise_extensions(cls, value: list[str]) -> list[str]:
        normalised: list[str] = []
        for extension in value:
            ext = extension.strip().lower()
            if not ext:
                continue
            if not ext.startswith("."):
                ext = f".{ext}"
            if ext not in normalised:
                normalised.append(ext)
        if not normalised:
            raise ValueError("At least one allowed extension is required")
        return normalised

    @field_validator("log_level")
    @classmethod
    def _normalise_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG", "NOTSET"}
        if level not in allowed:
            raise ValueError(f"log_level must be one of {sorted(allowed)}")
        return level

    def model_post_init(self, __context: object) -> None:
        # Absolute paths keep static mounting and URL generation stable when the
        # process is launched from a different working directory. Relative paths
        # are resolved against backend/, matching relative SQLite URLs.
        def resolve(path: Path) -> Path:
            expanded = path.expanduser()
            if expanded.is_absolute():
                return expanded.resolve()
            return (BASE_DIR / expanded).resolve()

        self.upload_dir = resolve(self.upload_dir)
        self.export_dir = resolve(self.export_dir)
        self.model_checkpoint_path = resolve(self.model_checkpoint_path)
        self.classifier_checkpoint_path = resolve(self.classifier_checkpoint_path)

    @property
    def cors_origin_list(self) -> list[str]:
        """Parse a comma-separated CORS origin setting."""

        raw = self.cors_origins.strip()
        if not raw:
            return []
        if raw == "*":
            return ["*"]
        return [origin.strip() for origin in raw.split(",") if origin.strip()]

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    def ensure_directories(self) -> None:
        """Create storage directories (idempotent)."""

        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.export_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings object."""

    return Settings()


settings: Settings = get_settings()
