"""Workspace API request and response schemas."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.workspace.models import WorkspaceFileRecord, WorkspaceRecord

__all__ = [
    "WorkspaceCreateRequest",
    "WorkspaceFileListResponse",
    "WorkspaceFileRecord",
    "WorkspaceRecord",
]


class WorkspaceCreateRequest(BaseModel):
    """Request to snapshot a repository into a new workspace."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str = Field(min_length=1, max_length=64)

    @field_validator("repository_id")
    @classmethod
    def _repository_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("repository_id must not be blank")
        return normalized


class WorkspaceFileListResponse(BaseModel):
    """Paged-free list of current workspace files."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: str
    total: int = Field(ge=0)
    files: tuple[WorkspaceFileRecord, ...]
