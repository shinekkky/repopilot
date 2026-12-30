"""Synchronous, request-scoped tool execution with policy and resource limits.

Architectural constraints implemented here:

- **The executor never holds a Session.** Every call opens its own
  ``DatabaseManager.session_scope()``, builds a ``RepositoryService`` through
  the shared factory, and closes the session before returning. SQLAlchemy
  sessions are not thread-safe and must never be shared across concurrent
  calls, so no session, service, argument, or result is stored on the
  executor itself.
- **The registry is shared, read-only application state.** The executor only
  looks tools up; it never registers or mutates registry state.
- **Tool instances are stateless** (enforced by ``BaseTool``), so the same
  frozen registry of instances can safely serve concurrent requests.
- **Timeouts are cooperative.** ``BaseTool.run`` is synchronous, so the
  executor checks the deadline before execution and immediately after the
  tool returns. Tools may also check it during execution via
  :func:`current_deadline` and :meth:`ToolDeadline.check`. A tool that does
  not cooperate cannot be interrupted; its late result is rejected on return.
- **The read-only policy is a capability boundary, not authentication.**
  ``ToolPolicy`` decides which tool definitions may run; it grants no user
  identity, no tenant isolation, and no sandbox.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import (
    RepoPilotError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolOutputTooLargeError,
    ToolPermissionDeniedError,
    ToolTimeoutError,
    ToolValidationError,
)
from app.core.logging import get_logger, redact_sensitive_data
from app.services.factory import (
    build_patch_service,
    build_repository_service,
    build_testing_service,
    build_workspace_service,
)
from app.tools.base import BaseTool
from app.tools.policy import ToolPolicy
from app.tools.registry import ToolRegistry
from app.tools.result import ToolErrorCode, ToolErrorDetail, ToolResult, normalize_json_value

logger = get_logger("repopilot.tools")

_TRUNCATION_MARKER = "…[truncated]"
_COMPACT_SEPARATORS = (",", ":")
_MAX_TRUNCATION_ROUNDS = 8
_TRUNCATION_SAFETY_CHARS = 8

_TOOL_ERROR_CODES: tuple[tuple[type[BaseException], ToolErrorCode], ...] = (
    (ToolNotFoundError, ToolErrorCode.TOOL_NOT_FOUND),
    (ToolValidationError, ToolErrorCode.TOOL_VALIDATION_ERROR),
    (ToolPermissionDeniedError, ToolErrorCode.TOOL_PERMISSION_DENIED),
    (ToolTimeoutError, ToolErrorCode.TOOL_TIMEOUT),
    (ToolOutputTooLargeError, ToolErrorCode.TOOL_OUTPUT_TOO_LARGE),
    (ToolExecutionError, ToolErrorCode.TOOL_EXECUTION_ERROR),
)


@dataclass(frozen=True)
class ToolDeadline:
    """Collaborative deadline for one synchronous tool execution.

    ``timeout_seconds`` comes from ``BaseTool.timeout_seconds`` when set, and
    from ``settings.tool_timeout_seconds`` otherwise. ``started_at`` is read
    from the executor's monotonic clock, never from wall time.
    """

    timeout_seconds: float
    started_at: float
    clock: Callable[[], float] = time.perf_counter

    @property
    def elapsed_seconds(self) -> float:
        """Return monotonic seconds elapsed since the execution started."""

        return max(0.0, self.clock() - self.started_at)

    @property
    def remaining_seconds(self) -> float:
        """Return seconds left before the deadline passes."""

        return self.timeout_seconds - self.elapsed_seconds

    def expired(self) -> bool:
        """Return whether the deadline has already passed."""

        return self.remaining_seconds <= 0.0

    def check(self) -> None:
        """Raise ``ToolTimeoutError`` when the deadline has already passed."""

        if self.expired():
            raise ToolTimeoutError(
                f"Tool execution exceeded its {self.timeout_seconds:g} second deadline",
                details={
                    "timeout_seconds": self.timeout_seconds,
                    "elapsed_seconds": round(self.elapsed_seconds, 6),
                },
            )


_CURRENT_DEADLINE: ContextVar[ToolDeadline | None] = ContextVar(
    "repopilot_tool_deadline",
    default=None,
)


def current_deadline() -> ToolDeadline | None:
    """Return the deadline for the tool execution running in this context.

    Synchronous tools with bounded work may call :meth:`ToolDeadline.check`
    on this value to abort cooperatively. Returns ``None`` outside execution.
    """

    return _CURRENT_DEADLINE.get()


def _serialized_length(value: Any) -> int:
    """Return the compact JSON character length of a normalized value."""

    return len(json.dumps(value, ensure_ascii=False, separators=_COMPACT_SEPARATORS))


class _CharBudget:
    """Track remaining serialized characters during recursive trimming."""

    __slots__ = ("remaining",)

    def __init__(self, remaining: int) -> None:
        self.remaining = max(0, remaining)

    def spend(self, cost: int) -> None:
        self.remaining = max(0, self.remaining - max(0, cost))


@dataclass
class _TrimStats:
    """Count elements and fields removed while trimming one payload."""

    dropped_items: int = 0
    dropped_fields: int = 0


def _fit_string(text: str, budget: _CharBudget) -> str:
    """Fit a string into the budget, appending a marker when cut."""

    if len(text) <= budget.remaining:
        budget.spend(len(text))
        return text
    if budget.remaining <= len(_TRUNCATION_MARKER):
        return ""
    allowed = budget.remaining - len(_TRUNCATION_MARKER)
    budget.spend(budget.remaining)
    return text[:allowed] + _TRUNCATION_MARKER


def _fit_value(value: Any, budget: _CharBudget, stats: _TrimStats) -> Any:
    """Recursively trim a normalized JSON value to the character budget.

    Strings are cut by characters, lists drop whole trailing elements, and
    mappings drop whole trailing keys. The value is already normalized, so
    trimming cannot reintroduce unsafe objects.
    """

    if isinstance(value, str):
        return _fit_string(value, budget)
    if isinstance(value, list):
        fitted: list[Any] = []
        for item in value:
            if budget.remaining <= 0:
                stats.dropped_items += 1
                continue
            cost = _serialized_length(item)
            if cost <= budget.remaining:
                budget.spend(cost)
                fitted.append(item)
            else:
                fitted.append(_fit_value(item, budget, stats))
        return fitted
    if isinstance(value, dict):
        fitted_mapping: dict[str, Any] = {}
        for key, item in value.items():
            if budget.remaining <= 0:
                stats.dropped_fields += 1
                continue
            cost = _serialized_length(item)
            if cost <= budget.remaining:
                budget.spend(cost)
                fitted_mapping[key] = item
            else:
                fitted_mapping[key] = _fit_value(item, budget, stats)
        return fitted_mapping
    # ints, floats, bools, and None are tiny; they pass through unchanged.
    return value


def _started_log_data(tool_name: str, raw_args: object) -> dict[str, object]:
    """Build safe start-log data: argument keys only, never values."""

    keys = sorted(str(key) for key in raw_args) if isinstance(raw_args, Mapping) else []
    return {"tool_name": tool_name, "argument_keys": keys, "argument_count": len(keys)}


def _to_error_detail(exc: Exception, tool_name: str) -> ToolErrorDetail:
    """Map any execution exception onto the stable ToolResult error contract.

    Expected ``RepoPilotError`` instances keep their message, retryability,
    and (redacted) details; codes outside the tool vocabulary are preserved in
    ``details.error_code``. Unexpected exceptions produce a generic message so
    tracebacks, paths, and connection strings never reach the caller.
    """

    code = ToolErrorCode.TOOL_EXECUTION_ERROR
    message = f"Tool '{tool_name}' failed unexpectedly"
    retryable = False
    error_details: dict[str, Any] = {}

    if isinstance(exc, RepoPilotError):
        retryable = exc.retryable
        for exception_type, mapped_code in _TOOL_ERROR_CODES:
            if isinstance(exc, exception_type):
                code = mapped_code
                break
        message = exc.message
        error_details = dict(redact_sensitive_data(exc.details))
        if code is ToolErrorCode.TOOL_EXECUTION_ERROR and exc.code != code.value:
            error_details["error_code"] = exc.code

    return ToolErrorDetail(
        code=code,
        message=message,
        retryable=retryable,
        details={"tool_name": tool_name, **error_details},
    )


class ToolExecutor:
    """Execute one tool call end to end and return a uniform ``ToolResult``.

    The executor is a short-lived object for one request or agent task. It
    combines shared application state (registry, database, settings) with the
    per-call pipeline: lookup, validation, authorization, deadline, session,
    execution, normalization, output limiting, and structured logging.

    ``execute`` never raises for expected failure modes — unknown tools,
    invalid arguments, denied permissions, timeouts, and tool exceptions are
    all converted into failed ``ToolResult`` payloads instead.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        database: DatabaseManager,
        settings: Settings,
        policy: ToolPolicy | None = None,
        logger: logging.Logger | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._registry = registry
        self._database = database
        self._settings = settings
        self._policy = policy if policy is not None else ToolPolicy()
        self._logger = logger if logger is not None else get_logger("repopilot.tools")
        self._clock = clock

    def execute(
        self,
        tool_name: str,
        raw_args: Mapping[str, object],
        context: object | None = None,
    ) -> ToolResult:
        """Run one tool and return a ``ToolResult`` without raising.

        Pipeline order: registry lookup → argument validation → authorization
        → deadline → session scope → execution → normalization → output
        limit. Nothing runs before authorization succeeds, and no session is
        opened before validation and authorization pass.
        """

        started_at = self._clock()
        execution_id = uuid4().hex
        self._logger.info(
            "tool.execution.started",
            extra={"data": _started_log_data(tool_name, raw_args)},
        )
        try:
            tool = self._registry.get(tool_name)
            validated_args = tool.validate(raw_args)
            self._policy.authorize(tool, context)
            deadline = ToolDeadline(
                timeout_seconds=self._resolve_timeout(tool),
                started_at=started_at,
                clock=self._clock,
            )
            deadline.check()
            with self._database.session_scope() as session:
                service = self._build_service(tool, session)
                deadline_token = _CURRENT_DEADLINE.set(deadline)
                try:
                    output = tool.run(validated_args, service)
                    deadline.check()
                finally:
                    _CURRENT_DEADLINE.reset(deadline_token)
        except Exception as exc:
            return self._failure_result(tool_name, exc, started_at, execution_id)

        return self._success_result(tool_name, tool, output, started_at, execution_id)

    def _build_service(self, tool: BaseTool, session: Session) -> object:
        """Build the service kind a tool declared via ``service_kind``."""

        kind = getattr(tool, "service_kind", "repository")
        if kind == "workspace":
            return build_workspace_service(session, self._database, self._settings)
        if kind == "patch":
            return build_patch_service(session, self._database, self._settings)
        if kind == "testing":
            return build_testing_service(session, self._database, self._settings)
        return build_repository_service(session, self._database, self._settings)

    def _resolve_timeout(self, tool: BaseTool) -> float:
        """Prefer the tool-level timeout, then the global setting."""

        if tool.timeout_seconds is not None:
            return float(tool.timeout_seconds)
        return float(self._settings.tool_timeout_seconds)

    def _resolve_output_limit(self, tool: BaseTool) -> int:
        """Prefer the tool-level output limit, then the global setting."""

        if tool.max_output_chars is not None:
            return int(tool.max_output_chars)
        return int(self._settings.tool_max_output_chars)

    def _duration_ms(self, started_at: float) -> float:
        """Return non-negative elapsed milliseconds from the monotonic clock."""

        return max(0.0, (self._clock() - started_at) * 1000.0)

    def _success_result(
        self,
        tool_name: str,
        tool: BaseTool,
        output: object,
        started_at: float,
        execution_id: str,
    ) -> ToolResult:
        """Normalize, size-limit, log, and package a successful execution."""

        duration_ms = self._duration_ms(started_at)
        limit = self._resolve_output_limit(tool)
        try:
            normalized = normalize_json_value(output)
            fitted, truncated, truncation_metadata = self._limit_output(
                tool_name,
                normalized,
                limit,
            )
        except ToolOutputTooLargeError as exc:
            return self._failure_result(tool_name, exc, started_at, execution_id)
        except ValueError as exc:
            return self._failure_result(
                tool_name,
                ToolExecutionError(
                    f"Tool '{tool_name}' produced output that could not be "
                    "normalized to a JSON-safe payload",
                    details={"tool_name": tool_name, "reason": str(exc)},
                ),
                started_at,
                execution_id,
            )

        result = ToolResult(
            tool_name=tool_name,
            success=True,
            data=fitted,
            execution_time_ms=duration_ms,
            truncated=truncated,
            metadata=truncation_metadata,
            execution_id=execution_id,
        )
        self._logger.info(
            "tool.execution.completed",
            extra={
                "data": {
                    "tool_name": tool_name,
                    "duration_ms": duration_ms,
                    "output_chars": _serialized_length(fitted),
                    "truncated": truncated,
                }
            },
        )
        return result

    def _limit_output(
        self,
        tool_name: str,
        normalized: Any,
        limit: int,
    ) -> tuple[Any, bool, dict[str, object]]:
        """Fit a normalized payload into ``limit`` serialized characters.

        Trimming is structural (cut strings, drop trailing list items, drop
        trailing mapping keys) and never reintroduces unsafe objects. Each
        round refits the original payload with a reduced budget to absorb
        serialization skeleton overhead; payloads that cannot fit even after
        all rounds are refused with ``ToolOutputTooLargeError``.
        """

        original_chars = _serialized_length(normalized)
        if original_chars <= limit:
            return normalized, False, {}

        budget_hint = limit
        for _ in range(_MAX_TRUNCATION_ROUNDS):
            stats = _TrimStats()
            fitted = _fit_value(normalized, _CharBudget(budget_hint), stats)
            final_chars = _serialized_length(fitted)
            if final_chars <= limit:
                metadata = {
                    "truncation": {
                        "limit_chars": limit,
                        "original_chars": original_chars,
                        "final_chars": final_chars,
                        "dropped_items": stats.dropped_items,
                        "dropped_fields": stats.dropped_fields,
                    }
                }
                return fitted, True, metadata
            budget_hint = max(
                0,
                budget_hint - (final_chars - limit) - _TRUNCATION_SAFETY_CHARS,
            )

        raise ToolOutputTooLargeError(
            f"Tool '{tool_name}' output could not be safely truncated to {limit} characters",
            details={
                "tool_name": tool_name,
                "limit_chars": limit,
                "original_chars": original_chars,
            },
        )

    def _failure_result(
        self,
        tool_name: str,
        exc: Exception,
        started_at: float,
        execution_id: str,
    ) -> ToolResult:
        """Convert any execution exception into a failed ``ToolResult``.

        Expected ``RepoPilotError`` failures log at warning level with their
        stable code; unexpected failures log the full traceback server-side
        via ``logger.exception`` and return a generic message to the caller.
        """

        duration_ms = self._duration_ms(started_at)
        detail = _to_error_detail(exc, tool_name)
        log_data = {
            "tool_name": tool_name,
            "duration_ms": duration_ms,
            "error_code": detail.code.value,
        }
        if isinstance(exc, RepoPilotError):
            self._logger.warning("tool.execution.failed", extra={"data": log_data})
        else:
            self._logger.exception("tool.execution.failed", extra={"data": log_data})
        return ToolResult(
            tool_name=tool_name,
            success=False,
            error=detail,
            execution_time_ms=duration_ms,
            execution_id=execution_id,
        )
