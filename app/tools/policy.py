"""Default-deny, read-only authorization policy for RepoPilot tools.

The policy is a capability boundary for tool definitions, not user
authentication, role-based access control, or a sandbox. It decides whether a
tool *may* run at all; it never inspects arguments and never executes tools.
"""

from __future__ import annotations

from typing import Any

from app.core.exceptions import ToolPermissionDeniedError
from app.tools.base import BaseTool, ToolPermission

#: Tool names allowed by the read-only policy. These are the five built-in
#: repository tools registered by the application. Names not in this set are
#: denied even when their declared permission is ``READ``.
READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "repository_summary",
        "search_symbols",
        "search_code",
        "get_dependencies",
        "build_context",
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
    """Authorize tools against the Phase 2 read-only allowlist.

    Authorization is default-deny on every axis: unknown tools, off-allowlist
    names, missing permissions, unrecognized permissions, and non-tool objects
    are all rejected. No failure mode grants access.
    """

    def authorize(self, tool: object, context: object | None = None) -> None:
        """Authorize ``tool`` for execution or raise ``ToolPermissionDeniedError``.

        ``context`` is reserved for a future caller/agent identity model and is
        deliberately ignored by this version; supplying a context never relaxes
        the read-only rule.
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
        if name not in READ_ONLY_TOOLS:
            raise ToolPermissionDeniedError(
                f"Tool '{name}' is not on the read-only allowlist",
                details={"tool_name": name},
            )

        permission = tool.permission
        if permission is not ToolPermission.READ:
            denied_details: dict[str, Any] = {
                "tool_name": name,
                "permission": _permission_detail(permission),
            }
            raise ToolPermissionDeniedError(
                f"Tool '{name}' does not carry read permission",
                details=denied_details,
            )
