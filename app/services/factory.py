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
from app.patch.service import PatchService
from app.services.repository_service import RepositoryService
from app.testing.service import TestingService
from app.workspace.service import WorkspaceService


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


def build_workspace_service(
    session: Session,
    database: DatabaseManager,
    settings: Settings,
) -> WorkspaceService:
    """Construct the workspace service for one execution scope."""

    return WorkspaceService(session, database, settings)


def build_patch_service(
    session: Session,
    database: DatabaseManager,
    settings: Settings,
) -> PatchService:
    """Construct the patch service for one execution scope."""

    return PatchService(session, database, settings)


def build_testing_service(
    session: Session,
    database: DatabaseManager,
    settings: Settings,
) -> TestingService:
    """Construct the test discovery/execution service for one execution scope."""

    return TestingService(session, database, settings)
