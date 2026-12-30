"""Unit tests for testing-tool contracts and the EXECUTE default-deny."""

from __future__ import annotations

import pytest
from app.core.exceptions import ToolPermissionDeniedError
from app.tools.base import ToolPermission
from app.tools.policy import ToolPolicy
from app.tools.testing import build_testing_tool_registry

pytestmark = pytest.mark.unit


def test_testing_tool_permissions_and_service_kind() -> None:
    tools = {tool.name: tool for tool in build_testing_tool_registry().list_tools()}

    assert tools["run_tests"].permission is ToolPermission.EXECUTE
    for name in ("discover_tests", "get_test_run", "list_test_runs", "analyze_test_failure"):
        assert tools[name].permission is ToolPermission.READ
    assert all(tool.service_kind == "testing" for tool in tools.values())


def test_run_tests_is_denied_by_policy() -> None:
    policy = ToolPolicy()

    with pytest.raises(ToolPermissionDeniedError) as exc_info:
        policy.authorize(build_testing_tool_registry().get("run_tests"))

    assert exc_info.value.details["tool_name"] == "run_tests"
    assert exc_info.value.details["permission"] == "execute"


def test_read_testing_tools_are_granted_by_policy() -> None:
    policy = ToolPolicy()

    for tool in build_testing_tool_registry().list_tools():
        if tool.permission is ToolPermission.READ:
            policy.authorize(tool)
