"""Persistence and presentation models for the patch engine.

A patch is an approval-gated, atomic set of file changes applied inside a
workspace. Before and after SHA-256 hashes are recorded per file so that apply
and rollback can detect and refuse conflicting concurrent modifications.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""

    return datetime.now(UTC)


class PatchStatus(StrEnum):
    """Approval and application lifecycle of a patch."""

    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    APPLIED = "applied"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"


class PatchOperation(StrEnum):
    """Per-file change kinds supported by the patch engine."""

    CREATE = "create"
    MODIFY = "modify"
    DELETE = "delete"


class Patch(Base):
    """One approval-gated, multi-file change set for a workspace."""

    __tablename__ = "patches"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=PatchStatus.PENDING_APPROVAL,
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    change_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    diff: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )

    changes: Mapped[list[PatchFileChange]] = relationship(
        back_populates="patch",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="PatchFileChange.id",
    )
    audit_records: Mapped[list[PatchAuditRecord]] = relationship(
        back_populates="patch",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="PatchAuditRecord.id",
    )


class PatchFileChange(Base):
    """One file change within a patch, with its content hashes."""

    __tablename__ = "patch_file_changes"
    __table_args__ = (UniqueConstraint("patch_id", "relative_path", name="uq_patch_change_path"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patch_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("patches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    relative_path: Mapped[str] = mapped_column(String(4096), nullable=False)
    before_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    after_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    patch: Mapped[Patch] = relationship(back_populates="changes")


class PatchAuditRecord(Base):
    """One auditable transition of a patch through its lifecycle."""

    __tablename__ = "patch_audit_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patch_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("patches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    patch: Mapped[Patch] = relationship(back_populates="audit_records")


class PatchChangeInput(BaseModel):
    """One requested change while creating a patch."""

    model_config = ConfigDict(extra="forbid")

    operation: PatchOperation
    path: str = Field(min_length=1, max_length=4096)
    content: str | None = Field(default=None)

    @field_validator("path")
    @classmethod
    def _path_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("path must not be blank")
        return normalized

    @model_validator(mode="after")
    def _content_matches_operation(self) -> PatchChangeInput:
        if self.operation is PatchOperation.DELETE:
            if self.content is not None:
                raise ValueError("delete changes must not carry content")
        elif self.content is None:
            raise ValueError("create and modify changes require content")
        return self


class PatchChangeRecord(BaseModel):
    """Public summary of one patch change."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    operation: str
    path: str
    before_hash: str | None = None
    after_hash: str | None = None


class PatchRecord(BaseModel):
    """Public patch metadata without file contents or diffs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    patch_id: str
    workspace_id: str
    status: str
    description: str | None = None
    change_count: int = Field(ge=0)
    created_at: datetime
    updated_at: datetime


class PatchPreview(BaseModel):
    """Patch metadata plus the rendered unified diff and per-file changes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    patch_id: str
    workspace_id: str
    status: str
    description: str | None = None
    change_count: int = Field(ge=0)
    diff: str
    changes: tuple[PatchChangeRecord, ...]
    created_at: datetime
    updated_at: datetime


class PatchIssue(BaseModel):
    """One validation issue found while validating a patch."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    message: str
    path: str | None = None


class PatchValidationReport(BaseModel):
    """Outcome of re-validating a patch against current workspace state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    patch_id: str
    valid: bool
    issues: tuple[PatchIssue, ...] = ()
