"""Built-in ``get_test_run`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.testing.service import TestingService


class GetTestRunArgs(BaseModel):
    """Arguments accepted by :class:`GetTestRunTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    run_id: str = Field(min_length=1, max_length=64)

    @field_validator("run_id")
    @classmethod
    def _run_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("run_id must not be blank")
        return normalized


class GetTestRunTool(BaseTool):
    """Return metadata for a persisted test run."""

    name = "get_test_run"
    description = "Return metadata for a test run."
    args_model = GetTestRunArgs
    permission = ToolPermission.READ
    service_kind = "testing"

    def run(self, args: BaseModel, service: TestingService) -> object:
        validated = cast(GetTestRunArgs, args)
        return service.get(validated.run_id).model_dump(mode="json")
