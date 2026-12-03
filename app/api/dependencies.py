"""FastAPI dependency providers."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import ConfigurationError


def get_app_settings(request: Request) -> Settings:
    """Return settings bound to the current application instance."""

    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise ConfigurationError("Application settings are not initialized")
    return settings


def get_app_database(request: Request) -> DatabaseManager:
    """Return the current application's database manager."""

    database = getattr(request.app.state, "db", None)
    if not isinstance(database, DatabaseManager):
        raise ConfigurationError("Application database is not initialized")
    return database


def get_session(
    database: Annotated[DatabaseManager, Depends(get_app_database)],
) -> Iterator[Session]:
    """Yield a transaction-scoped ORM session for request handlers."""

    with database.session_scope() as session:
        yield session


AppSettings = Annotated[Settings, Depends(get_app_settings)]
AppDatabase = Annotated[DatabaseManager, Depends(get_app_database)]
DatabaseSession = Annotated[Session, Depends(get_session)]
