"""SQLAlchemy engine, session factory, and ORM models.

SQLite is the default database. Relative SQLite paths are resolved against the
``backend/`` directory so the application behaves identically regardless of the
directory Uvicorn is launched from.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    select,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
)
from sqlalchemy.pool import StaticPool

from app.config import BASE_DIR, settings
from app.enums import DocumentStatus

logger = logging.getLogger(__name__)


def _resolve_database_url(url: str) -> str:
    """Resolve a relative SQLite path to a stable absolute path."""

    prefix = "sqlite:///"
    if not url.startswith(prefix):
        return url
    raw_path = url[len(prefix) :]
    if not raw_path or raw_path == ":memory:":
        return url
    path = Path(raw_path)
    if not path.is_absolute():
        path = (BASE_DIR / path).resolve()
    return f"sqlite:///{path.as_posix()}"


DATABASE_URL = _resolve_database_url(settings.database_url)
_IS_SQLITE = DATABASE_URL.startswith("sqlite")
_IS_MEMORY_SQLITE = _IS_SQLITE and ":memory:" in DATABASE_URL

_engine_kwargs: dict[str, Any] = {
    "pool_pre_ping": True,
    "future": True,
}
if _IS_SQLITE:
    _engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
if _IS_MEMORY_SQLITE:
    _engine_kwargs["poolclass"] = StaticPool

engine: Engine = create_engine(DATABASE_URL, **_engine_kwargs)


if _IS_SQLITE:

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            if not _IS_MEMORY_SQLITE:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()


SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
    future=True,
)


def utc_now() -> datetime:
    """Timezone-aware UTC now (SQLite stores it as a naive UTC value)."""

    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class DocumentRecord(Base):
    """One uploaded document and its processing outcome."""

    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)

    document_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    classification_confidence: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=DocumentStatus.PROCESSING.value,
        index=True,
    )
    processing_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    preview_image_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(200), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    fields: Mapped[list[ExtractedFieldRecord]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ExtractedFieldRecord.id",
    )
    validation_logs: Mapped[list[ValidationLog]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ValidationLog.created_at.desc()",
    )

    __table_args__ = (Index("ix_documents_type_status", "document_type", "status"),)


class ExtractedFieldRecord(Base):
    """A single structured field extracted from a document."""

    __tablename__ = "extracted_fields"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    field_name: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    bbox: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    page: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="HEURISTIC")
    # What the automated pipeline originally produced. Kept unchanged through
    # human review so analytics can measure how often the AI was right.
    # NULL means the field was added by a reviewer (or predates this column).
    machine_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    machine_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    machine_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    document: Mapped[DocumentRecord] = relationship(back_populates="fields")

    __table_args__ = (
        UniqueConstraint("document_id", "field_name", name="uq_document_field"),
        Index("ix_extracted_fields_name", "field_name"),
    )


class SearchIndexRecord(Base):
    """Cached search lines and sentence embeddings for one document.

    ``signature`` changes whenever the document's text or fields change, so
    stale entries are rebuilt lazily on the next search.
    """

    __tablename__ = "search_index"

    document_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("documents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    signature: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    lines: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    vectors: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class ValidationLog(Base):
    """An immutable snapshot of a validation run for a document."""

    __tablename__ = "validation_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    is_valid: Mapped[bool] = mapped_column(nullable=False, default=False)
    errors: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    rule_results: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    confidence_threshold: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.85
    )
    validation_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    document: Mapped[DocumentRecord] = relationship(back_populates="validation_logs")


#: Columns added after the first release: (table, column, SQL type).
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("extracted_fields", "machine_value", "TEXT"),
    ("extracted_fields", "machine_confidence", "FLOAT"),
    ("extracted_fields", "machine_source", "VARCHAR(32)"),
)


def _apply_additive_migrations() -> None:
    """Add nullable columns that older databases are missing.

    ``create_all`` never alters existing tables, so databases created before a
    column was introduced are upgraded here. Only additive, nullable columns
    are handled; anything more complex belongs in a real migration tool.
    """

    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table, column, sql_type in _ADDED_COLUMNS:
            if table not in tables:
                continue
            existing = {item["name"] for item in inspector.get_columns(table)}
            if column in existing:
                continue
            connection.execute(
                text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")
            )
            logger.info("Added column %s.%s", table, column)
            if column == "machine_value":
                # Fields not yet touched by a reviewer still hold the machine
                # output, so backfill them; reviewed fields stay unknown.
                connection.execute(
                    text(
                        "UPDATE extracted_fields SET machine_value = value, "
                        "machine_confidence = confidence, machine_source = source "
                        "WHERE source IN ('LAYOUTLM', 'HEURISTIC', 'ENSEMBLE', 'SCHEMA')"
                    )
                )


def init_db() -> None:
    """Create all tables and apply additive upgrades. Safe to call repeatedly."""

    Base.metadata.create_all(bind=engine)
    _apply_additive_migrations()
    logger.info("Database initialised at %s", DATABASE_URL)


def dispose_db() -> None:
    """Release all pooled database connections."""

    engine.dispose()
    logger.info("Database engine disposed")


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a session with rollback-on-error."""

    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Session context manager for worker threads and scripts."""

    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def recover_interrupted_documents() -> int:
    """Mark documents left in PROCESSING by a previous process as failed.

    A synchronous upload pipeline cannot legitimately survive a server restart,
    so these rows would otherwise remain stuck forever.
    """

    with session_scope() as db:
        documents = list(
            db.scalars(
                select(DocumentRecord).where(
                    DocumentRecord.status == DocumentStatus.PROCESSING.value
                )
            ).all()
        )
        for document in documents:
            document.status = DocumentStatus.FAILED.value
            document.error_message = (
                "Processing was interrupted by a server restart. Please retry."
            )
            document.updated_at = utc_now()
        if documents:
            logger.warning(
                "Recovered %d interrupted document(s) from a previous process",
                len(documents),
            )
        return len(documents)
