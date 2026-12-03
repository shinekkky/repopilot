"""SQLAlchemy persistence models for repository intelligence."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""

    return datetime.now(UTC)


class Repository(Base):
    """A scanned local repository."""

    __tablename__ = "repositories"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    root_path: Mapped[str] = mapped_column(String(4096), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ready")
    index_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    symbol_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )
    last_scan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    files: Mapped[list[RepositoryFile]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class RepositoryFile(Base):
    """A supported file belonging to a repository."""

    __tablename__ = "repository_files"
    __table_args__ = (
        UniqueConstraint("repository_id", "relative_path", name="uq_repository_file_path"),
        Index("ix_repository_files_repository_path", "repository_id", "relative_path"),
        Index("ix_repository_files_repository_language", "repository_id", "language"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    relative_path: Mapped[str] = mapped_column(String(4096), nullable=False)
    extension: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    language: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    classification: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    file_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_modified: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    is_binary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scan_status: Mapped[str] = mapped_column(String(32), nullable=False, default="ok")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    parse_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    parse_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)

    repository: Mapped[Repository] = relationship(back_populates="files")
    symbols: Mapped[list[Symbol]] = relationship(
        back_populates="file",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    import_records: Mapped[list[ImportRecord]] = relationship(
        back_populates="file",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Symbol(Base):
    """One module, class, method, or function extracted from source."""

    __tablename__ = "symbols"
    __table_args__ = (
        UniqueConstraint("repository_id", "symbol_id", name="uq_repository_symbol_id"),
        Index("ix_symbols_repository_name", "repository_id", "symbol_name"),
        Index("ix_symbols_repository_qualified", "repository_id", "qualified_name"),
        Index("ix_symbols_repository_type", "repository_id", "symbol_type"),
        Index("ix_symbols_repository_file", "repository_id", "file_path"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol_id: Mapped[str] = mapped_column(String(64), nullable=False)
    repository_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("repository_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_path: Mapped[str] = mapped_column(String(4096), nullable=False)
    symbol_name: Mapped[str] = mapped_column(String(512), nullable=False)
    symbol_type: Mapped[str] = mapped_column(String(32), nullable=False)
    qualified_name: Mapped[str] = mapped_column(String(2048), nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    signature: Mapped[str] = mapped_column(Text, nullable=False, default="")
    docstring: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_symbol: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    language: Mapped[str] = mapped_column(String(32), nullable=False, default="python")
    is_async: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    return_annotation: Mapped[str | None] = mapped_column(Text, nullable=True)
    parameters: Mapped[list[dict[str, object]]] = mapped_column(JSON, nullable=False, default=list)
    decorators: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    source_code: Mapped[str] = mapped_column(Text, nullable=False, default="")

    file: Mapped[RepositoryFile] = relationship(back_populates="symbols")


class ImportRecord(Base):
    """A static import statement extracted from a source file."""

    __tablename__ = "imports"
    __table_args__ = (
        Index("ix_imports_repository_file", "repository_id", "file_id"),
        Index("ix_imports_repository_module", "repository_id", "module_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("repository_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    module_name: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    imported_name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    alias: Mapped[str | None] = mapped_column(String(512), nullable=True)
    relative_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    import_type: Mapped[str] = mapped_column(String(16), nullable=False)
    source_line: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    raw_statement: Mapped[str] = mapped_column(Text, nullable=False, default="")

    file: Mapped[RepositoryFile] = relationship(back_populates="import_records")
