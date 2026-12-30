"""Workspace HTTP routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import AppDatabase, AppSettings, DatabaseSession
from app.api.schemas.workspace import (
    WorkspaceCreateRequest,
    WorkspaceFileListResponse,
    WorkspaceFileRecord,
    WorkspaceRecord,
)
from app.services.factory import build_workspace_service
from app.workspace.models import WorkspaceFileContent
from app.workspace.service import WorkspaceService

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def get_workspace_service(
    session: DatabaseSession,
    database: AppDatabase,
    settings: AppSettings,
) -> WorkspaceService:
    """Build the workspace use-case service for a request."""

    return build_workspace_service(session, database, settings)


WorkspaceServiceDep = Annotated[WorkspaceService, Depends(get_workspace_service)]


@router.post(
    "",
    response_model=WorkspaceRecord,
    status_code=status.HTTP_200_OK,
    summary="Create a workspace snapshot from a repository",
)
def create_workspace(
    payload: WorkspaceCreateRequest,
    service: WorkspaceServiceDep,
) -> WorkspaceRecord:
    """Snapshot an indexed repository into a new isolated workspace."""

    return service.create(payload.repository_id)


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceRecord,
    summary="Get workspace metadata",
)
def get_workspace(workspace_id: str, service: WorkspaceServiceDep) -> WorkspaceRecord:
    """Return workspace metadata without exposing its absolute directory path."""

    return service.get(workspace_id)


@router.get(
    "/{workspace_id}/files/content",
    response_model=WorkspaceFileContent,
    summary="Read one workspace file's text content",
)
def read_workspace_file(
    workspace_id: str,
    service: WorkspaceServiceDep,
    path: str = Query(min_length=1, max_length=4096, description="Workspace-relative file path"),
) -> WorkspaceFileContent:
    """Read a text file from a workspace."""

    return service.read_file(workspace_id, path)


@router.get(
    "/{workspace_id}/files",
    response_model=WorkspaceFileListResponse,
    summary="List current workspace files",
)
def list_workspace_files(
    workspace_id: str,
    service: WorkspaceServiceDep,
) -> WorkspaceFileListResponse:
    """List workspace files with their current SHA-256 hashes."""

    files: list[WorkspaceFileRecord] = service.list_files(workspace_id)
    return WorkspaceFileListResponse(
        workspace_id=workspace_id,
        total=len(files),
        files=tuple(files),
    )
