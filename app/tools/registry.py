"""Application-scoped registry for RepoPilot tools.

The registry is a pure, framework-free container: it never executes tools,
never holds services, sessions, or request state, and becomes immutable once
frozen. After :meth:`ToolRegistry.freeze` it is safe to share read-only across
requests and threads.

Tool definitions are validated by ``BaseTool`` at class-definition time
(including name format, permission, and argument model), so the registry only
verifies that registered objects satisfy the BaseTool contract and handles
name conflicts.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel

from app.core.exceptions import ToolNotFoundError, ToolRegistrationError
from app.tools.base import BaseTool


class ToolRegistry:
    """Own the set of tools available to one application instance."""

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}
        self._frozen = False

    @property
    def is_frozen(self) -> bool:
        """Whether the registry has been frozen against modification."""

        return self._frozen

    def freeze(self) -> None:
        """Forbid further registration. Repeated calls are idempotent."""

        self._frozen = True

    def register(self, tool: BaseTool, *, replace: bool = False) -> None:
        """Register a tool, or replace an existing name with ``replace=True``.

        Duplicate registration is rejected unless ``replace`` is explicit, and
        a frozen registry rejects every registration attempt.
        """

        if self._frozen:
            name = getattr(tool, "name", None)
            raise ToolRegistrationError(
                "Tool registry is frozen and cannot be modified",
                details={
                    "tool_name": name if isinstance(name, str) else None,
                    "replace": replace,
                },
            )
        if not isinstance(tool, BaseTool):
            raise ToolRegistrationError(
                "Only BaseTool instances can be registered",
                details={"tool_type": type(tool).__name__},
            )
        if tool.name in self._tools and not replace:
            raise ToolRegistrationError(
                f"Tool '{tool.name}' is already registered",
                details={"tool_name": tool.name},
            )
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool:
        """Return the tool registered under ``name`` (exact match)."""

        tool = self._tools.get(name)
        if tool is None:
            raise ToolNotFoundError(
                "Tool was not found in the registry",
                details={"tool_name": name},
            )
        return tool

    def unregister(self, name: str) -> BaseTool:
        """Remove and return the tool registered under ``name``.

        A frozen registry rejects removal, and removing an unregistered name
        raises :class:`ToolNotFoundError`, matching the lookup contract.
        """

        if self._frozen:
            raise ToolRegistrationError(
                "Tool registry is frozen and cannot be modified",
                details={"tool_name": name, "operation": "unregister"},
            )
        if name not in self._tools:
            raise ToolNotFoundError(
                "Tool was not found in the registry",
                details={"tool_name": name},
            )
        return self._tools.pop(name)

    def validate_arguments(self, name: str, arguments: Mapping[str, object]) -> BaseModel:
        """Validate ``arguments`` against the named tool's Pydantic model.

        This is the registry-level validation entry point: it looks up the tool
        and delegates to :meth:`BaseTool.validate`, so callers never touch the
        tool instance's argument model directly.
        """

        return self.get(name).validate(arguments)

    def has_tool(self, name: str) -> bool:
        """Return whether ``name`` is registered (exact match)."""

        return name in self._tools

    def list_tools(self) -> list[BaseTool]:
        """Return registered tools ordered by name, in a new list.

        The returned list is a copy; mutating it cannot change the registry.
        """

        return [self._tools[name] for name in sorted(self._tools)]

    def export_tool_schemas(self) -> list[dict[str, object]]:
        """Return OpenAI function schemas for all tools, ordered by name.

        Schemas are regenerated from ``BaseTool.json_schema()`` on every call,
        so callers cannot mutate registry state through the returned data.
        """

        return [tool.json_schema() for tool in self.list_tools()]
