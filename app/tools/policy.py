"""Default-deny authorization policy for RepoPilot tools.

The policy is a capability boundary for tool definitions, not user
authentication, role-based access control, or a sandbox. It decides whether a
tool *may* run at all; it never inspects arguments and never executes tools.

The agent is granted read access plus two non-destructive "proposal" writes
(``create_workspace`` copies into an isolated sandbox, ``create_patch`` records
a ``PENDING_APPROVAL`` proposal). Every other WRITE tool — approve, reject,
apply, rollback — and every EXECUTE tool is denied by default; those operations
are only reachable through the user-facing API and CLI, which call the patch
service directly and never go through this policy.
"""

from __future__ import annotations

from typing import Any

from app.core.exceptions import ToolPermissionDeniedError
from app.tools.base import BaseTool, ToolPermission

#: Repository read tools allowed by the original read-only policy.
READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "repository_summary",
        "search_symbols",
        "search_code",
        "get_dependencies",
        "build_context",
    }
)

#: Workspace and patch READ tools: inspect workspaces, read files, and
#: preview/validate patches without mutating anything.
WORKSPACE_READ_TOOLS: frozenset[str] = frozenset(
    {
        "get_workspace",
        "list_workspace_files",
        "read_workspace_file",
        "preview_patch",
        "validate_patch",
        "get_patch_status",
    }
)

#: Test-discovery/inspection READ tools. ``run_tests`` is deliberately absent:
#: it is EXECUTE and denied by default.
TESTING_READ_TOOLS: frozenset[str] = frozenset(
    {
        "discover_tests",
        "get_test_run",
        "list_test_runs",
        "analyze_test_failure",
    }
)

#: WRITE tools that only *propose* state and never mutate the original
#: repository or apply changes. ``create_workspace`` snapshots into an isolated
#: directory; ``create_patch`` writes a ``PENDING_APPROVAL`` record.
PROPOSAL_TOOLS: frozenset[str] = frozenset(
    {
        "create_workspace",
        "create_patch",
    }
)


def _permission_detail(permission: object) -> str | None:
    """Return a JSON-safe description of an unrecognized permission value."""

    if isinstance(permission, ToolPermission):
        return permission.value
    if isinstance(permission, str):
        return permission
    return None


class ToolPolicy:
    """Authorize tools against the read + proposal allowlists.

    Authorization is default-deny on every axis: unknown tools, off-allowlist
    names, missing permissions, unrecognized permissions, and non-tool objects
    are all rejected. No failure mode grants access.
    """

    def authorize(self, tool: object, context: object | None = None) -> None:
        """Authorize ``tool`` for execution or raise ``ToolPermissionDeniedError``.

        ``context`` is reserved for a future caller/agent identity model and is
        deliberately ignored by this version; supplying a context never relaxes
        the default-deny rule.
        """

        del context  # this version never grants access based on caller context

        if not isinstance(tool, BaseTool):
            raise ToolPermissionDeniedError(
                "Only BaseTool instances can be authorized for execution",
                details={"tool_type": type(tool).__name__},
            )

        name = tool.name
        if not isinstance(name, str) or not name:
            raise ToolPermissionDeniedError(
                "Tool has an invalid name and cannot be authorized",
                details={"tool_type": type(tool).__name__},
            )

        permission = tool.permission
        if permission is ToolPermission.READ:
            if name in (READ_ONLY_TOOLS | WORKSPACE_READ_TOOLS | TESTING_READ_TOOLS):
                return
            raise ToolPermissionDeniedError(
                f"Tool '{name}' is not on the read-only allowlist",
                details={"tool_name": name},
            )

        if permission is ToolPermission.WRITE and name in PROPOSAL_TOOLS:
            return

        denied_details: dict[str, Any] = {
            "tool_name": name,
            "permission": _permission_detail(permission),
        }
        raise ToolPermissionDeniedError(
            f"Tool '{name}' does not carry read permission",
            details=denied_details,
        )
