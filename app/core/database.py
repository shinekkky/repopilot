"""SQLAlchemy database foundation.

P0 establishes engine/session lifecycle and SQLite safety pragmas only. Domain
tables are introduced together with the features that own their data.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class DatabaseManager:
    """Own the application's SQLAlchemy engine and session factory."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        url = make_url(settings.database_url)
        engine_kwargs: dict[str, object] = {"pool_pre_ping": True}
        if url.get_backend_name() == "sqlite":
            engine_kwargs["connect_args"] = {"check_same_thread": False}
            if url.database == ":memory:":
                engine_kwargs["poolclass"] = StaticPool

        self._engine = create_engine(settings.database_url, **engine_kwargs)
        if self._engine.dialect.name == "sqlite":
            event.listen(self._engine, "connect", self._enable_sqlite_foreign_keys)

        self._session_factory = sessionmaker(
            bind=self._engine,
            class_=Session,
            autoflush=False,
            expire_on_commit=False,
        )

    @staticmethod
    def _enable_sqlite_foreign_keys(dbapi_connection: object, _connection_record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    @property
    def engine(self) -> Engine:
        """Expose the engine for diagnostics and future repository/index code."""

        return self._engine

    def initialize(self) -> None:
        """Create required directories and registered tables."""

        self._settings.ensure_runtime_directories()
        Base.metadata.create_all(self._engine)

    def check(self) -> bool:
        """Perform a real database round trip for readiness checks."""

        with self._engine.connect() as connection:
            return connection.execute(text("SELECT 1")).scalar_one() == 1

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        """Provide a transaction-scoped SQLAlchemy session."""

        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        """Release pooled database connections."""

        self._engine.dispose()
