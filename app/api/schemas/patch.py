"""Patch API request and response schemas."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.patch.models import PatchChangeInput, PatchPreview, PatchRecord, PatchValidationReport

__all__ = [
    "PatchChangeInput",
    "PatchCreateRequest",
    "PatchPreview",
    "PatchRecord",
    "PatchValidationReport",
]


class PatchCreateRequest(BaseModel):
    """Request to create a pending-approval patch."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=2000)
    changes: list[PatchChangeInput] = Field(min_length=1, max_length=100)

    @field_validator("workspace_id")
    @classmethod
    def _workspace_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("workspace_id must not be blank")
        return normalized
