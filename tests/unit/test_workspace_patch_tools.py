"""Unit tests for workspace and patch tool contracts and the default-deny policy."""

from __future__ import annotations

import pytest
from app.core.exceptions import ToolPermissionDeniedError
from app.patch.models import PatchChangeInput, PatchOperation
from app.tools.base import ToolPermission
from app.tools.patch import build_patch_tool_registry
from app.tools.patch.create_patch import CreatePatchArgs
from app.tools.policy import ToolPolicy
from app.tools.workspace import build_workspace_tool_registry
from app.tools.workspace.create_workspace import CreateWorkspaceTool
from app.tools.workspace.list_workspace_files import ListWorkspaceFilesTool
from pydantic import ValidationError

pytestmark = pytest.mark.unit


def test_workspace_tool_permissions_and_service_kind() -> None:
    tools = {tool.name: tool for tool in build_workspace_tool_registry().list_tools()}

    assert tools["create_workspace"].permission is ToolPermission.WRITE
    assert tools["get_workspace"].permission is ToolPermission.READ
    assert tools["list_workspace_files"].permission is ToolPermission.READ
    assert tools["read_workspace_file"].permission is ToolPermission.READ
    assert all(tool.service_kind == "workspace" for tool in tools.values())


def test_patch_tool_permissions_and_service_kind() -> None:
    tools = {tool.name: tool for tool in build_patch_tool_registry().list_tools()}

    assert tools["create_patch"].permission is ToolPermission.WRITE
    for name in (
        "preview_patch",
        "validate_patch",
        "get_patch_status",
    ):
        assert tools[name].permission is ToolPermission.READ
    for name in ("approve_patch", "reject_patch", "apply_patch", "rollback_patch"):
        assert tools[name].permission is ToolPermission.WRITE
    assert all(tool.service_kind == "patch" for tool in tools.values())


def test_proposal_write_tools_are_granted_by_policy() -> None:
    policy = ToolPolicy()

    policy.authorize(CreateWorkspaceTool())
    policy.authorize(build_patch_tool_registry().get("create_patch"))


def test_approval_and_apply_tools_are_denied_by_policy() -> None:
    policy = ToolPolicy()
    registry = build_patch_tool_registry()

    for name in ("approve_patch", "reject_patch", "apply_patch", "rollback_patch"):
        with pytest.raises(ToolPermissionDeniedError) as exc_info:
            policy.authorize(registry.get(name))

        assert exc_info.value.details["tool_name"] == name
        assert exc_info.value.details["permission"] == "write"


def test_read_workspace_patch_tools_are_granted_by_policy() -> None:
    policy = ToolPolicy()

    for tool in build_workspace_tool_registry().list_tools():
        if tool.permission is ToolPermission.READ:
            policy.authorize(tool)
    for tool in build_patch_tool_registry().list_tools():
        if tool.permission is ToolPermission.READ:
            policy.authorize(tool)


def test_create_patch_args_accept_changes() -> None:
    args = CreatePatchArgs(
        workspace_id="ws-1",
        changes=[PatchChangeInput(operation=PatchOperation.MODIFY, path="a.py", content="x = 1\n")],
    )

    assert len(args.changes) == 1


def test_create_patch_args_reject_empty_changes() -> None:
    with pytest.raises(ValidationError):
        CreatePatchArgs(workspace_id="ws-1", changes=[])


def test_list_workspace_files_projects_records() -> None:
    class StubService:
        def list_files(self, workspace_id: str) -> list[object]:
            class Record:
                def model_dump(self, mode: str) -> dict[str, object]:
                    return {
                        "relative_path": "a.py",
                        "file_size": 3,
                        "content_hash": "h",
                        "is_binary": False,
                    }

            return [Record()]

    payload = ListWorkspaceFilesTool().run(  # type: ignore[arg-type]
        ListWorkspaceFilesTool.args_model(workspace_id="ws-1"),
        StubService(),
    )

    assert payload["total"] == 1
    assert payload["files"][0]["relative_path"] == "a.py"
