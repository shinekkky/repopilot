"""Built-in ``run_tests`` tool.

``run_tests`` is an EXECUTE tool. It is denied by the default-deny policy, so
the agent can never run tests on its own. Test execution is a user-only
operation: the user-facing API and CLI call the testing service directly, which
re-checks the sandbox policy and requires a real container runtime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.testing.models import TestFramework
from app.tools.base import BaseTool, ToolPermission

if TYPE_CHECKING:
    from app.testing.service import TestingService


class RunTestsArgs(BaseModel):
    """Arguments accepted by :class:`RunTestsTool`."""

    model_config = ConfigDict(extra="forbid", strict=True)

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


class RunTestsTool(BaseTool):
    """Run tests inside a secure sandbox (user-only, EXECUTE)."""

    name = "run_tests"
    description = "Run workspace tests inside a secure sandbox."
    args_model = RunTestsArgs
    permission = ToolPermission.EXECUTE
    service_kind = "testing"

    def run(self, args: BaseModel, service: TestingService) -> object:
        validated = cast(RunTestsArgs, args)
        return service.run(
            validated.workspace_id,
            validated.framework,
            mode=validated.mode,
            target=validated.target,
            patch_id=validated.patch_id,
        ).model_dump(mode="json")
