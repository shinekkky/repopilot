"""Testing API request and response schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.testing.models import (
    DiscoveryReport,
    TestAnalysisReport,
    TestFramework,
    TestRunLogs,
    TestRunRecord,
)

__all__ = [
    "DiscoveryReport",
    "TestAnalysisReport",
    "TestDiscoverRequest",
    "TestRunListResponse",
    "TestRunLogs",
    "TestRunRecord",
    "TestRunRequest",
]


class TestDiscoverRequest(BaseModel):
    """Request to discover tests in a workspace."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(min_length=1, max_length=64)

    @field_validator("workspace_id")
    @classmethod
    def _workspace_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("workspace_id must not be blank")
        return normalized


class TestRunRequest(BaseModel):
    """Request to run tests in a workspace."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(min_length=1, max_length=64)
    framework: TestFramework = TestFramework.PYTEST
    mode: Literal["all", "file", "directory", "node", "discover", "module"] = "all"
    target: str | None = Field(default=None, max_length=4096)
    patch_id: str | None = Field(default=None, max_length=64)

    @field_validator("workspace_id")
    @classmethod
    def _workspace_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("workspace_id must not be blank")
        return normalized


class TestRunListResponse(BaseModel):
    """Paged list of persisted test runs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: str | None = None
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1)
    runs: tuple[TestRunRecord, ...]
