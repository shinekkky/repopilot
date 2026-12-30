"""Built-in ``discover_tests`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.testing.service import TestingService


class DiscoverTestsArgs(BaseModel):
    """Arguments accepted by :class:`DiscoverTestsTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    workspace_id: str = Field(min_length=1, max_length=64)

    @field_validator("workspace_id")
    @classmethod
    def _workspace_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("workspace_id must not be blank")
        return normalized


class DiscoverTestsTool(BaseTool):
    """Discover tests in a workspace without executing anything."""

    name = "discover_tests"
    description = "Discover pytest/unittest tests in a workspace without executing code."
    args_model = DiscoverTestsArgs
    permission = ToolPermission.READ
    service_kind = "testing"

    def run(self, args: BaseModel, service: TestingService) -> object:
        validated = cast(DiscoverTestsArgs, args)
        return service.discover(validated.workspace_id).model_dump(mode="json")
