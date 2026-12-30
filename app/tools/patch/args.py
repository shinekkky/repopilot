"""Shared argument model for patch-id-only tools."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PatchIdArgs(BaseModel):
    """A single non-blank patch ID."""

    model_config = ConfigDict(extra="forbid", strict=True)

    patch_id: str = Field(min_length=1, max_length=64)

    @field_validator("patch_id")
    @classmethod
    def _patch_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("patch_id must not be blank")
        return normalized
