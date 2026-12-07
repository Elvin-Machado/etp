"""FastAPI application entrypoint.

Run with:
    uvicorn app.main:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.routes_documents import router as documents_router
from app.api.routes_search import router as search_router
from app.config import settings
from app.database import (
    SessionLocal,
    dispose_db,
    init_db,
    recover_interrupted_documents,
)
from app.pipeline.classifier import get_document_classifier
from app.pipeline.extractor import get_extractor
from app.schemas import HealthResponse
from app.search import get_encoder

logger = logging.getLogger("app.main")


def _configure_logging() -> None:
    level = getattr(logging, settings.log_level, logging.INFO)
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    logging.getLogger("app").setLevel(level)
    logging.getLogger("uvicorn.error").setLevel(level)


_configure_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings.ensure_directories()
    init_db()
    recovered = recover_interrupted_documents()
    checkpoint = Path(settings.model_checkpoint_path)
    checkpoint_ready = (checkpoint / "config.json").is_file()
    logger.info(
        "%s v%s starting (env=%s, db=%s, uploads=%s, layoutlm=%s)",
        settings.app_name,
        settings.app_version,
        settings.environment,
        settings.database_url,
        settings.upload_dir,
        "checkpoint found" if checkpoint_ready else "heuristic fallback",
    )
    if recovered:
        logger.info("Recovered %d interrupted document(s)", recovered)
    # Load the models up front so the first upload is not slow and a broken
    # checkpoint is reported at startup instead of silently mid-request.
    extractor = get_extractor(settings)
    if (
        settings.enable_layoutlm
        and extractor.checkpoint_available()
        and not extractor.load()
    ):
        logger.warning("Extraction model unavailable: %s", extractor.load_error)
    classifier = get_document_classifier(settings)
    if (
        settings.enable_layoutlm_classifier
        and classifier.checkpoint_available()
        and not classifier.load()
    ):
        logger.warning("Classifier model unavailable: %s", classifier.load_error)
    encoder = get_encoder()
    if encoder is not None and not encoder.load():
        logger.warning("Semantic search unavailable; using keyword search only")
    try:
        yield
    finally:
        dispose_db()
        logger.info("Application shutdown complete")


# The static mount requires the directory to exist before the app is built.
settings.ensure_directories()

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "Intelligent Document Processing and Automation System. Upload invoices, "
        "receipts, application forms, or identity documents for OCR, LayoutLMv3 "
        "field extraction, rule-based validation, human review, and reporting."
    ),
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

_origins = settings.cors_origin_list
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials="*" not in _origins,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Process-Time-Ms"],
)


@app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.2f}"
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error for %s %s", request.method, request.url.path)
    detail = str(exc) if settings.debug else "Internal server error"
    return JSONResponse(status_code=500, content={"detail": detail})


app.include_router(documents_router, prefix=settings.api_v1_prefix)
app.include_router(search_router, prefix=settings.api_v1_prefix)
app.mount(
    "/files",
    StaticFiles(directory=str(settings.upload_dir)),
    name="files",
)


def _health_payload() -> HealthResponse:
    database_status = "ok"
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Database health check failed")
        database_status = "error"
    checkpoint = Path(settings.model_checkpoint_path)
    extractor = get_extractor(settings)
    classifier = get_document_classifier(settings)
    return HealthResponse(
        status="ok" if database_status == "ok" else "degraded",
        version=settings.app_version,
        database=database_status,
        layoutlm_enabled=settings.enable_layoutlm,
        checkpoint_available=settings.enable_layoutlm
        and (checkpoint / "config.json").is_file(),
        extraction_model_loaded=extractor.model_loaded,
        classifier_model_loaded=classifier.model_loaded,
        extraction_mode=(
            "layoutlmv3+heuristics" if extractor.model_loaded else "heuristics-only"
        ),
        model_error=extractor.load_error if not extractor.model_loaded else None,
    )


@app.get("/", tags=["system"], summary="Service metadata")
def root() -> dict[str, object]:
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
        "docs": "/docs",
        "openapi": "/openapi.json",
        "health": f"{settings.api_v1_prefix}/health",
        "api_base": settings.api_v1_prefix,
        "supported_document_types": [
            "INVOICE",
            "RECEIPT",
            "APPLICATION_FORM",
            "IDENTITY_DOC",
        ],
    }


@app.get("/health", response_model=HealthResponse, tags=["system"])
@app.get(
    f"{settings.api_v1_prefix}/health",
    response_model=HealthResponse,
    tags=["system"],
)
def health() -> HealthResponse:
    return _health_payload()


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.debug,
        log_level=settings.log_level.lower(),
    )
