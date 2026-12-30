"""Persistence and presentation models for isolated workspaces.

A workspace is a copy-on-snapshot directory populated from an indexed
repository. The original repository is never referenced by the workspace for
writes; every file operation is confined to the workspace directory.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""

    return datetime.now(UTC)


class WorkspaceStatus(StrEnum):
    """Lifecycle states of a workspace."""

    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETED = "deleted"


class Workspace(Base):
    """One isolated working copy derived from a repository snapshot."""

    __tablename__ = "workspaces"
    __table_args__ = (Index("ix_workspaces_repository", "repository_id"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    repository_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=WorkspaceStatus.ACTIVE)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )

    files: Mapped[list[WorkspaceFile]] = relationship(
        back_populates="workspace",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class WorkspaceFile(Base):
    """Immutable snapshot metadata for one file copied into a workspace.

    ``content_hash`` records the SHA-256 of the file at snapshot time. The live
    file lives on disk inside the workspace directory and may be modified by an
    applied patch; the snapshot record is never updated to reflect that, so it
    always describes the pristine state.
    """

    __tablename__ = "workspace_files"
    __table_args__ = (Index("ix_workspace_files_workspace_path", "workspace_id", "relative_path"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    relative_path: Mapped[str] = mapped_column(String(4096), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    workspace: Mapped[Workspace] = relationship(back_populates="files")


class WorkspaceRecord(BaseModel):
    """Public workspace metadata. The absolute directory path is never exposed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: str
    repository_id: str
    status: str
    file_count: int = Field(ge=0)
    total_bytes: int = Field(ge=0)
    created_at: datetime
    updated_at: datetime


class WorkspaceFileRecord(BaseModel):
    """Public metadata for one workspace file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    relative_path: str
    file_size: int = Field(ge=0)
    content_hash: str
    is_binary: bool = False


class WorkspaceFileContent(BaseModel):
    """The full text content of one workspace file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: str
    path: str
    content: str
    content_hash: str
    file_size: int = Field(ge=0)
    line_count: int = Field(ge=0)

    @field_validator("path")
    @classmethod
    def _path_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("path must not be blank")
        return normalized
