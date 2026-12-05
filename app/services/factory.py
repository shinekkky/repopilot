"""Shared construction of application services.

API routes and the tool executor must build ``RepositoryService`` through this
factory so that service wiring is defined in exactly one place. The factory
itself stays trivial: it creates a service bound to the session of the current
execution scope.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import DatabaseManager
from app.services.repository_service import RepositoryService


def build_repository_service(
    session: Session,
    database: DatabaseManager,
    settings: Settings,
) -> RepositoryService:
    """Construct the shared repository service for one execution scope.

    ``session`` must belong to the caller's current ``session_scope``; the
    service must never outlive that scope.
    """

    return RepositoryService(session, database, settings)
