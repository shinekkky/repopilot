"""Planner contract and implementations.

The planner is the only place a model decision enters the loop. Everything a
planner emits is reduced to a validated :class:`AgentAction`; the runtime and
the tool executor re-validate the action and arguments before anything runs.
Planners never return hidden model reasoning — only a short, auditable
``reasoning_summary``.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from app.agent.models import (
    AgentAction,
    AgentActionType,
    AgentContext,
    AgentMessage,
)
from app.core.config import Settings
from app.core.exceptions import AgentPlanningError, AgentProviderUnavailableError
from app.tools.result import ToolResult

_VALID_ACTION_TYPES = {AgentActionType.TOOL_CALL.value, AgentActionType.FINAL_ANSWER.value}


def parse_action(
    response: object,
    *,
    available_tools: Collection[str] | None = None,
) -> AgentAction:
    """Parse a model response into a validated :class:`AgentAction`.

    Raises :class:`AgentPlanningError` for invalid JSON, unknown action types,
    malformed tool names/content, non-mapping arguments, or tool names outside
    ``available_tools``. Raw inputs are never echoed into error details.
    """

    payload = _coerce_response_payload(response)

    raw_type = payload.get("type")
    if raw_type not in _VALID_ACTION_TYPES:
        raise AgentPlanningError(
            "Planner action must have type 'tool_call' or 'final_answer'",
            details={"type": _safe_type_value(raw_type)},
        )

    reasoning_summary = _optional_string(payload.get("reasoning_summary"), "reasoning_summary")

    if raw_type == AgentActionType.TOOL_CALL.value:
        tool_name = payload.get("tool_name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            raise AgentPlanningError("tool_call action requires a non-blank tool_name")
        if available_tools is not None and tool_name not in available_tools:
            raise AgentPlanningError(
                f"Planner selected an unknown tool '{tool_name}'",
                details={"tool_name": tool_name},
            )
        arguments = payload.get("arguments", {})
        if not isinstance(arguments, Mapping):
            raise AgentPlanningError("tool_call arguments must be a JSON object")
        return AgentAction(
            type=AgentActionType.TOOL_CALL,
            tool_name=tool_name,
            arguments=dict(arguments),
            reasoning_summary=reasoning_summary,
        )

    content = payload.get("content")
    if not isinstance(content, str) or not content.strip():
        raise AgentPlanningError("final_answer action requires non-blank content")
    return AgentAction(
        type=AgentActionType.FINAL_ANSWER,
        content=content,
        reasoning_summary=reasoning_summary,
    )


def _coerce_response_payload(response: object) -> dict[str, Any]:
    if isinstance(response, str):
        try:
            decoded = json.loads(response)
        except json.JSONDecodeError as exc:
            raise AgentPlanningError("Planner response is not valid JSON") from exc
    elif isinstance(response, Mapping):
        decoded = dict(response)
    else:
        raise AgentPlanningError("Planner response must be a JSON object")
    if not isinstance(decoded, dict):
        raise AgentPlanningError("Planner response must be a JSON object")
    return decoded


def _safe_type_value(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _optional_string(value: object, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value or None
    raise AgentPlanningError(f"'{field}' must be a string when provided")


@runtime_checkable
class Planner(Protocol):
    """Contract every planner implements."""

    def plan(
        self,
        task: str,
        context: AgentContext,
        available_tools: Sequence[dict[str, Any]],
    ) -> AgentAction: ...

    def parse_action(
        self,
        response: object,
        *,
        available_tools: Collection[str] | None = None,
    ) -> AgentAction: ...

    def observe(self, result: ToolResult) -> None: ...


class MockPlanner:
    """Deterministic planner for tests and offline execution.

    When constructed without a ``script`` it runs a fixed sequence over the
    built-in repository tools (summary → search_code → search_symbols →
    build_context → get_dependencies) and then emits a final answer summarising
    the collected tool output. A caller may pass an explicit ``script`` of
    :class:`AgentAction` values to drive a specific multi-round scenario.
    """

    def __init__(self, script: Sequence[AgentAction] | None = None) -> None:
        self._script: list[AgentAction] | None = list(script) if script is not None else None
        self._cursor = 0
        self._observations: list[ToolResult] = []

    def observe(self, result: ToolResult) -> None:
        """Record a tool result so the final answer can cite real evidence."""

        self._observations.append(result)

    def parse_action(
        self,
        response: object,
        *,
        available_tools: Collection[str] | None = None,
    ) -> AgentAction:
        """Delegate to the shared strict parser."""

        return parse_action(response, available_tools=available_tools)

    def plan(
        self,
        task: str,
        context: AgentContext,
        available_tools: Sequence[dict[str, Any]],
    ) -> AgentAction:
        """Return the next scripted action or a final answer when exhausted."""

        if self._script is None:
            self._script = self._default_script(context, available_tools)
        if self._cursor < len(self._script):
            action = self._script[self._cursor]
            self._cursor += 1
            return action
        return self._final_answer(task)

    def _final_answer(self, task: str) -> AgentAction:
        lines = [f"Completed repository analysis for task: {task}"]
        lines.append(f"Tool calls performed: {len(self._observations)}")
        evidence = _collect_evidence(self._observations)
        if evidence:
            lines.append("Evidence:")
            lines.extend(f"- {entry}" for entry in evidence)
        else:
            lines.append("Evidence: no matching code found in the indexed repository.")
        return AgentAction(
            type=AgentActionType.FINAL_ANSWER,
            content="\n".join(lines),
            reasoning_summary="Deterministic mock planner completed its script",
        )

    @staticmethod
    def _default_script(
        context: AgentContext,
        available_tools: Sequence[dict[str, Any]],
    ) -> list[AgentAction]:
        repository_id = context.repository_id
        if not repository_id:
            return []
        names = {_schema_name(schema) for schema in available_tools}
        actions: list[AgentAction] = []

        def add(tool_name: str, arguments: dict[str, Any], summary: str) -> None:
            if tool_name in names:
                actions.append(
                    AgentAction(
                        type=AgentActionType.TOOL_CALL,
                        tool_name=tool_name,
                        arguments=arguments,
                        reasoning_summary=summary,
                    )
                )

        add("repository_summary", {"repository_id": repository_id}, "Inspect repository metadata")
        add("search_code", {"repository_id": repository_id, "query": context.task}, "Search code")
        add("search_symbols", {"repository_id": repository_id}, "List indexed symbols")
        add(
            "build_context",
            {"repository_id": repository_id, "task": context.task},
            "Build task context",
        )
        add("get_dependencies", {"repository_id": repository_id}, "Inspect import graph")
        return actions


def _schema_name(schema: dict[str, Any]) -> str | None:
    function = schema.get("function")
    if not isinstance(function, Mapping):
        return None
    name = function.get("name")
    return name if isinstance(name, str) else None


def _collect_evidence(observations: Sequence[ToolResult], *, limit: int = 8) -> list[str]:
    """Extract short, file/line-anchored evidence bullets from tool results."""

    entries: list[str] = []
    seen: set[tuple[str, str, int]] = set()
    for result in observations:
        if not result.success or result.data is None:
            continue
        data = result.data
        if result.tool_name == "search_code":
            for item in data.get("results", []):
                entries.extend(_evidence_bullets(item, seen, limit - len(entries)))
        elif result.tool_name == "search_symbols":
            for item in data.get("symbols", []):
                entries.extend(_evidence_bullets(item, seen, limit - len(entries)))
        elif result.tool_name == "build_context":
            for item in data.get("code_snippets", []):
                entries.extend(_evidence_bullets(item, seen, limit - len(entries)))
        if len(entries) >= limit:
            break
    return entries[:limit]


def _evidence_bullets(
    item: object,
    seen: set[tuple[str, str, int]],
    remaining: int,
) -> list[str]:
    if remaining <= 0 or not isinstance(item, Mapping):
        return []
    file_path = item.get("file_path")
    name = item.get("symbol_name") or item.get("qualified_name") or "code"
    start_line = item.get("start_line")
    if not isinstance(file_path, str) or not isinstance(name, str):
        return []
    line = start_line if isinstance(start_line, int) and start_line >= 1 else None
    key = (file_path, name, line or 0)
    if key in seen:
        return []
    seen.add(key)
    location = f"{file_path}:{line}" if line else file_path
    return [f"{location} {name}"]


class LLMPlanner:
    """Model-backed planner using the project's OpenAI-compatible configuration.

    ``plan`` raises :class:`AgentProviderUnavailableError` immediately when no
    API key is configured and never fabricates a successful model call. A
    caller may inject a client for tests; otherwise the client is built lazily
    from :class:`Settings`.
    """

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client
        self._observations: list[ToolResult] = []

    def observe(self, result: ToolResult) -> None:
        self._observations.append(result)

    def parse_action(
        self,
        response: object,
        *,
        available_tools: Collection[str] | None = None,
    ) -> AgentAction:
        return parse_action(response, available_tools=available_tools)

    def plan(
        self,
        task: str,
        context: AgentContext,
        available_tools: Sequence[dict[str, Any]],
    ) -> AgentAction:
        if not self._settings.llm_enabled:
            raise AgentProviderUnavailableError(
                "LLM provider unavailable: no API key is configured"
            )

        client = self._client if self._client is not None else self._build_client()
        messages = self._messages(task)
        names = {_schema_name(schema) for schema in available_tools}
        try:
            response = client.chat.completions.create(
                model=self._settings.llm_model,
                messages=messages,
                tools=list(available_tools),
                tool_choice="auto",
                timeout=self._settings.llm_timeout_seconds,
            )
        except Exception as exc:
            raise AgentPlanningError("LLM provider call failed") from exc

        message = response.choices[0].message
        if getattr(message, "tool_calls", None):
            tool_call = message.tool_calls[0]
            function = tool_call.function
            try:
                arguments = json.loads(function.arguments or "{}")
            except json.JSONDecodeError as exc:
                raise AgentPlanningError("LLM returned invalid tool-call arguments") from exc
            if not isinstance(arguments, dict):
                raise AgentPlanningError("LLM returned non-object tool-call arguments")
            return AgentAction(
                type=AgentActionType.TOOL_CALL,
                tool_name=function.name,
                arguments=arguments,
                reasoning_summary="Model selected a tool call",
            )

        content = message.content or ""
        try:
            return self.parse_action(content, available_tools=names)
        except AgentPlanningError:
            if not content.strip():
                raise AgentPlanningError("LLM returned an empty response") from None
            return AgentAction(
                type=AgentActionType.FINAL_ANSWER,
                content=content,
                reasoning_summary="Model produced a final answer",
            )

    def _messages(self, task: str) -> list[dict[str, Any]]:
        system = AgentMessage(
            role="system",
            content=(
                "You are RepoPilot, a repository analysis agent. Use the read tools "
                "to gather evidence, and use create_workspace and create_patch to "
                "propose changes in an isolated workspace. Never request approval, "
                "application, rollback, or execute tools."
            ),
        )
        user = AgentMessage(role="user", content=task)
        return [
            {"role": system.role, "content": system.content},
            {"role": user.role, "content": user.content},
        ]

    def _build_client(self) -> Any:
        from openai import OpenAI  # imported lazily; openai is a declared dependency

        key = self._settings.llm_api_key
        return OpenAI(
            api_key=key.get_secret_value() if key is not None else None,
            base_url=self._settings.llm_base_url,
            max_retries=self._settings.llm_max_retries,
        )
