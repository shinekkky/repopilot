"""Built-in ``analyze_test_failure`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.testing.service import TestingService


class AnalyzeTestFailureArgs(BaseModel):
    """Arguments accepted by :class:`AnalyzeTestFailureTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    run_id: str = Field(min_length=1, max_length=64)

    @field_validator("run_id")
    @classmethod
    def _run_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("run_id must not be blank")
        return normalized


class AnalyzeTestFailureTool(BaseTool):
    """Analyze a test run's failures and correlate them with patch files."""

    name = "analyze_test_failure"
    description = "Analyze a test run's failures with evidence classification."
    args_model = AnalyzeTestFailureArgs
    permission = ToolPermission.READ
    service_kind = "testing"

    def run(self, args: BaseModel, service: TestingService) -> object:
        validated = cast(AnalyzeTestFailureArgs, args)
        return service.analyze(validated.run_id).model_dump(mode="json")
