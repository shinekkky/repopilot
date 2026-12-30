"""Unit tests for the default-deny read-only tool policy."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from app.core.exceptions import ToolPermissionDeniedError
from app.tools.base import BaseTool, ToolPermission
from app.tools.policy import READ_ONLY_TOOLS, ToolPolicy
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService


pytestmark = pytest.mark.unit


class ProbeArgs(BaseModel):
    """Argument model for policy probe tools."""

    query: str = Field(min_length=1, description="Probe query")


class WhitelistedTool(BaseTool):
    """A tool whose name is on the read-only allowlist."""

    name = "search_code"
    description = "Policy probe on the read-only allowlist."
    args_model = ProbeArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise NotImplementedError


class OffListTool(BaseTool):
    """A valid read-only tool whose name is not on the allowlist."""

    name = "unit_off_list_probe"
    description = "Policy probe outside the read-only allowlist."
    args_model = ProbeArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise NotImplementedError


def test_read_only_allowlist_contains_the_builtin_names() -> None:
    assert (
        frozenset(
            {
                "repository_summary",
                "search_symbols",
                "search_code",
                "get_dependencies",
                "build_context",
            }
        )
        == READ_ONLY_TOOLS
    )


def test_read_permission_and_allowlisted_name_pass() -> None:
    ToolPolicy().authorize(WhitelistedTool())


def test_off_allowlist_tool_is_denied() -> None:
    with pytest.raises(ToolPermissionDeniedError, match="allowlist") as exc_info:
        ToolPolicy().authorize(OffListTool())

    assert exc_info.value.code == "tool_permission_denied"
    assert exc_info.value.details == {"tool_name": "unit_off_list_probe"}


def test_unknown_tool_name_is_denied() -> None:
    # Simulate a tool whose name no longer matches any allowlisted entry.
    WhitelistedTool.name = "totally_unknown_name"
    try:
        with pytest.raises(ToolPermissionDeniedError, match="allowlist"):
            ToolPolicy().authorize(WhitelistedTool())
    finally:
        WhitelistedTool.name = "search_code"


def test_non_read_permission_is_denied() -> None:
    # BaseTool only permits READ at definition time; simulate a mutated or
    # future permission value without expanding the production enum.
    WhitelistedTool.permission = "write"  # type: ignore[assignment]
    try:
        with pytest.raises(ToolPermissionDeniedError, match="read permission") as exc_info:
            ToolPolicy().authorize(WhitelistedTool())
    finally:
        WhitelistedTool.permission = ToolPermission.READ

    assert exc_info.value.details["tool_name"] == "search_code"
    assert exc_info.value.details["permission"] == "write"


def test_missing_permission_is_denied() -> None:
    WhitelistedTool.permission = None  # type: ignore[assignment]
    try:
        with pytest.raises(ToolPermissionDeniedError, match="read permission"):
            ToolPolicy().authorize(WhitelistedTool())
    finally:
        WhitelistedTool.permission = ToolPermission.READ


def test_unrecognized_permission_object_is_denied() -> None:
    class FakePermission:
        pass

    WhitelistedTool.permission = FakePermission()  # type: ignore[assignment]
    try:
        with pytest.raises(ToolPermissionDeniedError) as exc_info:
            ToolPolicy().authorize(WhitelistedTool())
    finally:
        WhitelistedTool.permission = ToolPermission.READ

    assert exc_info.value.details["permission"] is None


@pytest.mark.parametrize("candidate", [object(), "search_code", 42, WhitelistedTool])
def test_non_base_tool_objects_are_denied(candidate: object) -> None:
    with pytest.raises(ToolPermissionDeniedError, match="BaseTool instances") as exc_info:
        ToolPolicy().authorize(candidate)

    assert exc_info.value.details == {"tool_type": type(candidate).__name__}


def test_maliciously_renamed_tool_is_denied() -> None:
    # Simulate a class whose name was mutated after definition-time checks.
    WhitelistedTool.name = "search_code; DROP TABLE symbols"
    try:
        with pytest.raises(ToolPermissionDeniedError, match="allowlist"):
            ToolPolicy().authorize(WhitelistedTool())
    finally:
        WhitelistedTool.name = "search_code"


def test_empty_tool_name_is_denied() -> None:
    WhitelistedTool.name = ""
    try:
        with pytest.raises(ToolPermissionDeniedError, match="invalid name"):
            ToolPolicy().authorize(WhitelistedTool())
    finally:
        WhitelistedTool.name = "search_code"


def test_none_context_is_accepted() -> None:
    ToolPolicy().authorize(WhitelistedTool(), None)


def test_context_never_relaxes_the_read_only_rule() -> None:
    class TrustedContext:
        """Stands in for any future caller-identity model."""

        is_admin = True

    # Allowed tool stays allowed with a context.
    ToolPolicy().authorize(WhitelistedTool(), TrustedContext())

    # Denied tool stays denied no matter what the context claims.
    with pytest.raises(ToolPermissionDeniedError):
        ToolPolicy().authorize(OffListTool(), TrustedContext())


def _permission_probe(permission: ToolPermission) -> BaseTool:
    """Build an allowlisted-name tool carrying the given permission."""

    return type(
        "PermissionProbe",
        (BaseTool,),
        {
            "name": "search_code",
            "description": "Permission probe for policy tests.",
            "args_model": ProbeArgs,
            "permission": permission,
            "run": lambda self, args, service: None,
        },
    )()


@pytest.mark.parametrize(
    ("permission", "expected"),
    [
        (ToolPermission.WRITE, "write"),
        (ToolPermission.EXECUTE, "execute"),
    ],
)
def test_write_and_execute_permissions_are_denied(
    permission: ToolPermission,
    expected: str,
) -> None:
    with pytest.raises(ToolPermissionDeniedError, match="read permission") as exc_info:
        ToolPolicy().authorize(_permission_probe(permission))

    assert exc_info.value.details["permission"] == expected
