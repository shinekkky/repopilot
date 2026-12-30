"""Built-in ``list_test_runs`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.testing.service import TestingService


class ListTestRunsArgs(BaseModel):
    """Arguments accepted by :class:`ListTestRunsTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    workspace_id: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)

    @field_validator("workspace_id")
    @classmethod
    def _workspace_id_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class ListTestRunsTool(BaseTool):
    """List persisted test runs."""

    name = "list_test_runs"
    description = "List persisted test runs, optionally filtered by workspace."
    args_model = ListTestRunsArgs
    permission = ToolPermission.READ
    service_kind = "testing"

    def run(self, args: BaseModel, service: TestingService) -> object:
        validated = cast(ListTestRunsArgs, args)
        runs, total = service.list(
            workspace_id=validated.workspace_id,
            limit=validated.limit,
            offset=validated.offset,
        )
        return {
            "total": total,
            "offset": validated.offset,
            "limit": validated.limit,
            "runs": [run.model_dump(mode="json") for run in runs],
        }
