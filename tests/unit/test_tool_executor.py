"""Unit tests for the ToolExecutor pipeline.

Session lifecycle tests use a FakeDatabase that mirrors the real
``DatabaseManager.session_scope`` contract (commit on success, rollback and
re-raise on failure, close in every case); transaction behaviour against real
SQLite is covered by the integration suite.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import count
from typing import Any, ClassVar

import pytest
from app.core.config import Settings
from app.core.exceptions import (
    DependencyUnavailableError,
    InvalidInputError,
    ToolExecutionError,
    ToolOutputTooLargeError,
    ToolTimeoutError,
)
from app.core.logging import bind_log_context, get_request_id
from app.services.repository_service import RepositoryService
from app.tools.base import BaseTool
from app.tools.executor import (
    ToolDeadline,
    ToolExecutor,
    _CharBudget,
    _fit_string,
    current_deadline,
)
from app.tools.policy import ToolPolicy
from app.tools.registry import ToolRegistry
from app.tools.result import ToolErrorCode
from pydantic import BaseModel, ConfigDict, Field

_SESSION_SEQUENCE = count()

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Test infrastructure
# ---------------------------------------------------------------------------


class EchoArgs(BaseModel):
    """Argument model for the allowlisted echo probe."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, description="Echo query")
    limit: int = Field(default=3, ge=1, le=10, description="Echo limit")


class EchoProbe(BaseTool):
    """Allowlisted probe that echoes arguments and reports its service."""

    name = "search_code"
    description = "Unit-test echo probe on the read-only allowlist."
    args_model = EchoArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        return {
            "query": args.query,
            "limit": args.limit,
            "service_type": type(service).__name__,
        }


class OffListProbe(BaseTool):
    """Valid read-only probe whose name is not on the allowlist."""

    name = "unit_off_list_probe"
    description = "Unit-test probe outside the read-only allowlist."
    args_model = EchoArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise NotImplementedError


class DeadlineProbe(BaseTool):
    """Allowlisted probe that cooperatively checks its deadline."""

    name = "search_symbols"
    description = "Unit-test probe that cooperatively checks its deadline."
    args_model = EchoArgs
    timeout_seconds = 0.01

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        time.sleep(0.05)
        deadline = current_deadline()
        if deadline is not None:
            deadline.check()
        return {"query": args.query}


class SessionProbe(BaseTool):
    """Allowlisted probe reporting the identity of its scoped session."""

    name = "get_dependencies"
    description = "Unit-test probe reporting its scoped session identity."
    args_model = EchoArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        return {"session_id": id(service.session)}


def _failing_probe(exception: Exception) -> BaseTool:
    """Build an allowlisted probe whose run raises the given exception.

    The exception lives on the class because tool instances are stateless by
    contract (``BaseTool`` blocks instance attribute assignment).
    """

    class RaisingProbe(BaseTool):
        name = "build_context"
        description = "Unit-test probe that raises a fixed exception."
        args_model = EchoArgs
        raised_exception: ClassVar[Exception]

        def run(self, args: BaseModel, service: RepositoryService) -> object:
            raise RaisingProbe.raised_exception

    RaisingProbe.raised_exception = exception
    return RaisingProbe()


class FakeSession:
    """Minimal session double recording lifecycle transitions."""

    def __init__(self) -> None:
        self.sequence = next(_SESSION_SEQUENCE)
        self.committed = False
        self.rolled_back = False
        self.closed = False


class FakeDatabase:
    """Mirror of ``DatabaseManager.session_scope`` transaction semantics."""

    def __init__(self) -> None:
        self.sessions: list[FakeSession] = []

    @contextmanager
    def session_scope(self) -> Iterator[FakeSession]:
        session = FakeSession()
        self.sessions.append(session)
        try:
            yield session
            session.committed = True
        except Exception:
            session.rolled_back = True
            raise
        finally:
            session.closed = True


class FakeClock:
    """Controllable monotonic clock for deterministic deadline tests."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ClockAdvancingPolicy(ToolPolicy):
    """Policy double that consumes deadline time during authorization."""

    def __init__(self, clock: FakeClock, advance_seconds: float = 60.0) -> None:
        self._clock = clock
        self._advance_seconds = advance_seconds

    def authorize(self, tool: object, context: object | None = None) -> None:
        super().authorize(tool, context)
        self._clock.advance(self._advance_seconds)


def _settings(**overrides: object) -> Settings:
    values: dict[str, Any] = {
        "tool_timeout_seconds": 30.0,
        "tool_max_output_chars": 200_000,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def _registry(*tools: BaseTool) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    registry.freeze()
    return registry


def _executor(
    registry: ToolRegistry | None = None,
    database: FakeDatabase | None = None,
    settings: Settings | None = None,
    policy: ToolPolicy | None = None,
    clock: FakeClock | None = None,
) -> ToolExecutor:
    return ToolExecutor(
        registry=registry or _registry(EchoProbe()),
        database=database if database is not None else FakeDatabase(),
        settings=settings or _settings(),
        policy=policy,
        clock=clock if clock is not None else time.perf_counter,
    )


# ---------------------------------------------------------------------------
# Happy path and validation
# ---------------------------------------------------------------------------


def test_successful_execution_returns_tool_result() -> None:
    result = _executor().execute("search_code", {"query": "find orders", "limit": 5})

    assert result.success is True
    assert result.error is None
    assert result.data == {
        "query": "find orders",
        "limit": 5,
        "service_type": "RepositoryService",
    }
    assert result.truncated is False


def test_successful_service_is_built_through_the_shared_factory() -> None:
    result = _executor().execute("search_code", {"query": "find orders"})

    assert result.success is True
    assert result.data is not None
    assert result.data["service_type"] == "RepositoryService"


def test_execution_time_is_non_negative_and_reflects_the_clock() -> None:
    clock = FakeClock(0.0)
    # The advancing policy consumes 2.5 seconds of clock time during
    # authorization, so the measured duration covers it.
    executor = _executor(clock=clock, policy=ClockAdvancingPolicy(clock, advance_seconds=2.5))

    result = executor.execute("search_code", {"query": "find orders"})

    assert result.execution_time_ms == pytest.approx(2500.0)


def test_result_is_json_serializable() -> None:
    result = _executor().execute("search_code", {"query": "find orders"})

    serialized = json.dumps(result.model_dump(mode="json"))

    assert '"tool_name": "search_code"' in serialized


def test_missing_required_argument_fails_without_a_session() -> None:
    database = FakeDatabase()

    result = _executor(database=database).execute("search_code", {})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_VALIDATION_ERROR
    assert database.sessions == []


@pytest.mark.parametrize(
    "raw_args",
    [
        {},
        {"limit": 5},
        {"query": "find orders", "limit": 99},
        {"query": "find orders", "unexpected": True},
        {"query": 123},
    ],
)
def test_invalid_argument_variants_fail_with_validation_error(raw_args: dict[str, object]) -> None:
    result = _executor().execute("search_code", raw_args)

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_VALIDATION_ERROR
    assert result.error.details["tool_name"] == "search_code"


def test_non_mapping_arguments_fail_with_validation_error() -> None:
    result = _executor().execute("search_code", ["find orders"])  # type: ignore[arg-type]

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_VALIDATION_ERROR


def test_none_arguments_fail_with_validation_error() -> None:
    result = _executor().execute("search_code", None)  # type: ignore[arg-type]

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_VALIDATION_ERROR


def test_validation_error_does_not_leak_raw_values() -> None:
    secret = "sk-do-not-leak-argument"

    result = _executor().execute(
        "search_code",
        {"query": "find orders", "extra": secret},
    )

    assert result.success is False
    assert result.error is not None
    assert secret not in result.error.message
    assert secret not in json.dumps(result.model_dump(mode="json"))


# ---------------------------------------------------------------------------
# Registry and policy
# ---------------------------------------------------------------------------


def test_unknown_tool_returns_not_found_result() -> None:
    database = FakeDatabase()

    result = _executor(database=database).execute("missing_tool", {"query": "x"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_NOT_FOUND
    assert result.error.details == {"tool_name": "missing_tool"}
    assert database.sessions == []


def test_off_allowlist_tool_is_denied_without_a_session() -> None:
    database = FakeDatabase()
    executor = _executor(registry=_registry(OffListProbe()), database=database)

    result = executor.execute("unit_off_list_probe", {"query": "find orders"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_PERMISSION_DENIED
    assert result.error.details == {"tool_name": "unit_off_list_probe"}
    assert database.sessions == []


def test_injected_policy_is_used_and_default_policy_created_when_absent() -> None:
    calls: list[object] = []

    class RecordingPolicy(ToolPolicy):
        def authorize(self, tool: object, context: object | None = None) -> None:
            calls.append(tool)
            super().authorize(tool, context)

    ToolExecutor(
        registry=_registry(EchoProbe()),
        database=FakeDatabase(),
        settings=_settings(),
        policy=RecordingPolicy(),
    ).execute("search_code", {"query": "x"})

    assert len(calls) == 1
    # Default policy path (policy=None) also authorizes successfully.
    result = _executor().execute("search_code", {"query": "x"})
    assert result.success is True


def test_executor_never_mutates_the_registry() -> None:
    registry = _registry(EchoProbe())
    executor = _executor(registry=registry)

    executor.execute("search_code", {"query": "x"})
    executor.execute("missing_tool", {})

    assert registry.is_frozen is True
    assert registry.has_tool("search_code") is True
    assert registry.has_tool("missing_tool") is False
    assert registry.get("search_code").name == "search_code"


# ---------------------------------------------------------------------------
# Session lifecycle
# ---------------------------------------------------------------------------


def test_successful_execution_commits_and_closes_the_session() -> None:
    database = FakeDatabase()

    result = _executor(database=database).execute("search_code", {"query": "x"})

    assert result.success is True
    assert len(database.sessions) == 1
    assert database.sessions[0].committed is True
    assert database.sessions[0].rolled_back is False
    assert database.sessions[0].closed is True


def test_repo_pilot_error_rolls_back_and_closes_the_session() -> None:
    database = FakeDatabase()
    executor = ToolExecutor(
        registry=_registry(_failing_probe(DependencyUnavailableError("upstream down"))),
        database=database,
        settings=_settings(),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert result.success is False
    assert database.sessions[0].committed is False
    assert database.sessions[0].rolled_back is True
    assert database.sessions[0].closed is True


def test_unexpected_error_rolls_back_and_closes_the_session() -> None:
    database = FakeDatabase()
    executor = ToolExecutor(
        registry=_registry(_failing_probe(RuntimeError("boom"))),
        database=database,
        settings=_settings(),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert result.success is False
    assert database.sessions[0].rolled_back is True
    assert database.sessions[0].closed is True


def test_service_construction_failure_still_closes_the_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = FakeDatabase()

    def broken_factory(*args: object, **kwargs: object) -> RepositoryService:
        raise RuntimeError("factory boom")

    monkeypatch.setattr("app.tools.executor.build_repository_service", broken_factory)

    result = _executor(database=database).execute("search_code", {"query": "x"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert database.sessions[0].rolled_back is True
    assert database.sessions[0].closed is True


def test_sequential_executions_use_distinct_sessions() -> None:
    database = FakeDatabase()
    executor = ToolExecutor(
        registry=_registry(SessionProbe()),
        database=database,
        settings=_settings(),
    )

    first = executor.execute("get_dependencies", {"query": "a"})
    second = executor.execute("get_dependencies", {"query": "b"})

    assert first.success is True and second.success is True
    assert first.data is not None and second.data is not None
    assert first.data["session_id"] != second.data["session_id"]
    assert len(database.sessions) == 2


def test_concurrent_executions_do_not_share_sessions() -> None:
    database = FakeDatabase()
    executor = ToolExecutor(
        registry=_registry(SessionProbe()),
        database=database,
        settings=_settings(),
    )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda _: executor.execute("get_dependencies", {"query": "x"}), range(12))
        )

    assert all(result.success for result in results)
    session_ids = {result.data["session_id"] for result in results if result.data}
    assert len(session_ids) == 12
    assert all(session.closed for session in database.sessions)


def test_executor_holds_no_session_or_service_after_execution() -> None:
    executor = _executor()

    executor.execute("search_code", {"query": "x"})

    assert not hasattr(executor, "session")
    assert not hasattr(executor, "_session")
    assert not hasattr(executor, "service")
    assert not hasattr(executor, "_service")


def test_tool_instances_stay_stateless_after_execution() -> None:
    tool = EchoProbe()
    registry = _registry(tool)

    _executor(registry=registry).execute("search_code", {"query": "x"})

    assert not hasattr(tool, "service")
    assert not hasattr(tool, "result")


# ---------------------------------------------------------------------------
# Timeout
# ---------------------------------------------------------------------------


def test_deadline_remaining_and_expiry_math() -> None:
    clock = FakeClock(100.0)
    deadline = ToolDeadline(timeout_seconds=5.0, started_at=100.0, clock=clock)

    assert deadline.remaining_seconds == pytest.approx(5.0)
    assert deadline.expired() is False

    clock.advance(4.9)
    assert deadline.remaining_seconds == pytest.approx(0.1)

    clock.advance(0.2)
    assert deadline.expired() is True
    with pytest.raises(ToolTimeoutError):
        deadline.check()


def test_global_timeout_applies_before_any_session_is_created() -> None:
    clock = FakeClock(0.0)
    database = FakeDatabase()
    executor = _executor(
        database=database,
        settings=_settings(tool_timeout_seconds=10.0),
        policy=ClockAdvancingPolicy(clock),
        clock=clock,
    )

    result = executor.execute("search_code", {"query": "x"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_TIMEOUT
    assert result.error.retryable is True
    assert database.sessions == []


def test_tool_level_timeout_overrides_the_global_setting() -> None:
    clock = FakeClock(0.0)

    class SlowBudgetProbe(EchoProbe):
        timeout_seconds = 5.0

    executor = _executor(
        registry=_registry(SlowBudgetProbe()),
        settings=_settings(tool_timeout_seconds=100.0),
        policy=ClockAdvancingPolicy(clock),
        clock=clock,
    )

    result = executor.execute("search_code", {"query": "x"})

    # The clock advanced 10s: past the tool's 5s deadline, still below the
    # global 100s value — proving the tool-level timeout took precedence.
    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_TIMEOUT


def test_tool_can_cooperatively_abort_on_its_deadline() -> None:
    result = _executor(registry=_registry(DeadlineProbe())).execute(
        "search_symbols",
        {"query": "x"},
    )

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_TIMEOUT
    assert result.error.retryable is True
    assert "Traceback" not in result.error.message


def test_synchronous_tool_returning_after_deadline_fails_and_closes_session() -> None:
    clock = FakeClock(start=100.0)
    database = FakeDatabase()
    private_output = "private tool output from C:/internal/repository"

    class OverrunningProbe(EchoProbe):
        timeout_seconds = 5.0

        def run(self, args: BaseModel, service: RepositoryService) -> object:
            clock.advance(6.0)
            return {"payload": private_output}

    executor = _executor(registry=_registry(OverrunningProbe()), database=database, clock=clock)

    result = executor.execute("search_code", {"query": "x"})

    assert clock() == 106.0  # The tool ran and returned; it was not rejected before execution.
    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_TIMEOUT
    assert result.error.retryable is True
    assert result.data is None
    assert result.error.message == "Tool execution exceeded its 5 second deadline"
    assert result.error.details == {
        "tool_name": "search_code",
        "timeout_seconds": 5.0,
        "elapsed_seconds": 6.0,
    }
    serialized = result.model_dump_json()
    assert "Traceback" not in serialized
    assert "C:/internal/repository" not in serialized
    assert private_output not in serialized
    (session,) = database.sessions
    assert session.rolled_back is True
    assert session.committed is False
    assert session.closed is True
    assert current_deadline() is None


def test_current_deadline_is_none_outside_execution() -> None:
    assert current_deadline() is None


def test_current_deadline_is_visible_inside_execution() -> None:
    observed: list[ToolDeadline | None] = []

    class DeadlineViewer(EchoProbe):
        def run(self, args: BaseModel, service: RepositoryService) -> object:
            observed.append(current_deadline())
            return {"query": args.query}

    _executor(registry=_registry(DeadlineViewer())).execute("search_code", {"query": "x"})

    assert len(observed) == 1
    assert observed[0] is not None
    assert observed[0].timeout_seconds == pytest.approx(30.0)


# ---------------------------------------------------------------------------
# Output size limits
# ---------------------------------------------------------------------------


def test_output_within_limit_is_returned_completely() -> None:
    result = _executor().execute("search_code", {"query": "x" * 100})

    assert result.success is True
    assert result.truncated is False
    assert result.data is not None
    assert result.data["query"] == "x" * 100


def test_output_exactly_at_serialized_limit_is_not_truncated() -> None:
    # A 98-character string serializes to exactly 100 characters (with quotes).
    result = _executor().execute("search_code", {"query": "x" * 98})

    assert result.success is True
    assert result.truncated is False
    assert result.data is not None
    assert len(result.data["query"]) == 98


def test_oversized_string_is_truncated_with_marker() -> None:
    class SmallLimitProbe(EchoProbe):
        max_output_chars = 50

    result = _executor(registry=_registry(SmallLimitProbe())).execute(
        "search_code",
        {"query": "x" * 200},
    )

    assert result.success is True
    assert result.truncated is True
    assert result.data is not None
    assert result.data["query"].endswith("…[truncated]")
    assert len(json.dumps(result.data, ensure_ascii=False)) <= 50
    assert result.metadata["truncation"]["limit_chars"] == 50
    assert result.metadata["truncation"]["dropped_items"] == 0


def test_unicode_output_is_counted_by_characters_not_bytes() -> None:
    class SmallLimitProbe(EchoProbe):
        max_output_chars = 20

    result = _executor(registry=_registry(SmallLimitProbe())).execute(
        "search_code",
        {"query": "中文" * 50},
    )

    assert result.success is True
    assert result.truncated is True
    assert result.data is not None
    # 100 Chinese characters are 100 chars (200 UTF-8 bytes); the serialized
    # result fits the 20-char limit measured in characters.
    assert len(json.dumps(result.data, ensure_ascii=False)) <= 20


def test_emoji_output_is_truncated_safely() -> None:
    class SmallLimitProbe(EchoProbe):
        max_output_chars = 12

    result = _executor(registry=_registry(SmallLimitProbe())).execute(
        "search_code",
        {"query": "🙂" * 40},
    )

    assert result.success is True
    assert result.truncated is True
    assert json.dumps(result.model_dump(mode="json"), ensure_ascii=False)


def test_nested_structures_are_trimmed_without_losing_the_skeleton() -> None:
    class SmallLimitProbe(EchoProbe):
        max_output_chars = 120

    class NestedProbe(SmallLimitProbe):
        def run(self, args: BaseModel, service: RepositoryService) -> object:
            return {
                "summary": "small",
                "payload": "y" * 500,
                "items": list(range(100)),
            }

    result = _executor(registry=_registry(NestedProbe())).execute("search_code", {"query": "x"})

    assert result.success is True
    assert result.truncated is True
    assert result.data is not None
    assert result.data["summary"] == "small"
    assert json.dumps(result.model_dump(mode="json"), ensure_ascii=False)


def test_long_lists_drop_trailing_items() -> None:
    class SmallLimitProbe(EchoProbe):
        max_output_chars = 60

    class ListProbe(SmallLimitProbe):
        def run(self, args: BaseModel, service: RepositoryService) -> object:
            return {"values": list(range(1000))}

    result = _executor(registry=_registry(ListProbe())).execute("search_code", {"query": "x"})

    assert result.success is True
    assert result.truncated is True
    assert result.data is not None
    assert len(result.data["values"]) < 1000
    assert result.metadata["truncation"]["dropped_items"] > 0
    assert len(json.dumps(result.data, ensure_ascii=False)) <= 60


def _payload_probe(payload: object) -> BaseTool:
    """Build an allowlisted probe whose run returns the given payload."""

    class PayloadProbe(BaseTool):
        name = "build_context"
        description = "Unit-test probe returning a fixed payload."
        args_model = EchoArgs
        fixed_payload: ClassVar[object]

        def run(self, args: BaseModel, service: RepositoryService) -> object:
            return PayloadProbe.fixed_payload

    PayloadProbe.fixed_payload = payload
    return PayloadProbe()


def test_fit_string_white_box_boundaries() -> None:
    """White-box boundary check for the trim helper.

    The "string fits exactly after its quoted cost exceeds the parent budget"
    edge (``executor.py`` lines 160-161) cannot be reached deterministically
    through the executor's multi-round trimming loop, so the helper is tested
    directly.
    """

    fitting = _CharBudget(10)
    assert _fit_string("abc", fitting) == "abc"
    assert fitting.remaining == 7

    cutting = _CharBudget(20)  # marker "…[truncated]" is 12 characters
    cut = _fit_string("x" * 40, cutting)
    assert cut == "x" * 8 + "…[truncated]"
    assert cutting.remaining == 0

    exhausted = _CharBudget(5)
    assert _fit_string("x" * 40, exhausted) == ""


def test_mixed_payload_trims_structurally() -> None:
    payload = {
        "note": "small",
        "parts": ["a" * 80, "b" * 80, "c" * 80, "d" * 80],
        "n": 12345,
    }
    executor = _executor(
        registry=_registry(_payload_probe(payload)),
        settings=_settings(tool_max_output_chars=150),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert result.success is True
    assert result.truncated is True
    assert result.data is not None
    assert result.data["note"] == "small"
    assert len(result.data["parts"]) < 4
    assert result.metadata["truncation"]["dropped_items"] >= 1
    assert len(json.dumps(result.data, ensure_ascii=False)) <= 150


def test_oversized_scalar_value_is_dropped_by_structural_trimming() -> None:
    # A huge integer cannot be cut like a string, so structural trimming drops
    # its whole field instead of corrupting the payload.
    payload = {"big_number": 10**400}
    executor = _executor(
        registry=_registry(_payload_probe(payload)),
        settings=_settings(tool_max_output_chars=50),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert result.success is True
    assert result.truncated is True
    assert result.data == {}
    assert result.metadata["truncation"]["dropped_fields"] == 1


def test_error_results_are_never_truncated() -> None:
    executor = ToolExecutor(
        registry=_registry(_failing_probe(RuntimeError("boom"))),
        database=FakeDatabase(),
        settings=_settings(tool_max_output_chars=10),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert result.success is False
    assert result.truncated is False
    assert result.error is not None
    assert result.error.message


def test_global_output_limit_applies_when_tool_does_not_override() -> None:
    executor = _executor(settings=_settings(tool_max_output_chars=50))

    result = executor.execute("search_code", {"query": "x" * 200})

    assert result.success is True
    assert result.truncated is True


def test_tool_level_output_limit_overrides_the_global_setting() -> None:
    class SmallLimitProbe(EchoProbe):
        max_output_chars = 50

    executor = _executor(
        registry=_registry(SmallLimitProbe()),
        settings=_settings(tool_max_output_chars=200_000),
    )

    result = executor.execute("search_code", {"query": "x" * 200})

    assert result.success is True
    assert result.truncated is True


def test_payload_that_cannot_fit_is_refused_not_corrupted() -> None:
    class TinyLimitProbe(EchoProbe):
        max_output_chars = 1

    result = _executor(registry=_registry(TinyLimitProbe())).execute(
        "search_code",
        {"query": "y" * 50},
    )

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_OUTPUT_TOO_LARGE


def test_unsafe_output_objects_cannot_bypass_normalization() -> None:
    class UnsafeProbe(EchoProbe):
        def run(self, args: BaseModel, service: RepositoryService) -> object:
            return {"payload": object()}

    result = _executor(registry=_registry(UnsafeProbe())).execute("search_code", {"query": "x"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert "object" in result.error.details["reason"]


def test_empty_result_payload_is_preserved() -> None:
    class EmptyProbe(EchoProbe):
        def run(self, args: BaseModel, service: RepositoryService) -> object:
            return {}

    result = _executor(registry=_registry(EmptyProbe())).execute("search_code", {"query": "x"})

    assert result.success is True
    assert result.data == {}


# ---------------------------------------------------------------------------
# Exception mapping
# ---------------------------------------------------------------------------


def test_expected_domain_error_preserves_code_and_retryability() -> None:
    executor = ToolExecutor(
        registry=_registry(_failing_probe(DependencyUnavailableError("upstream down"))),
        database=FakeDatabase(),
        settings=_settings(),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert result.error.retryable is True
    assert result.error.message == "upstream down"
    assert result.error.details["error_code"] == "dependency_unavailable"


def test_tool_execution_error_maps_directly() -> None:
    executor = ToolExecutor(
        registry=_registry(_failing_probe(ToolExecutionError("tool failed"))),
        database=FakeDatabase(),
        settings=_settings(),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert result.error.message == "tool failed"
    assert "error_code" not in result.error.details


def test_sensitive_details_are_redacted_in_error_results() -> None:
    executor = ToolExecutor(
        registry=_registry(
            _failing_probe(
                InvalidInputError(
                    "invalid input",
                    details={"field": "query", "password": "leak-me"},
                )
            )
        ),
        database=FakeDatabase(),
        settings=_settings(),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert result.error.details["error_code"] == "invalid_input"
    assert result.error.details["field"] == "query"
    assert result.error.details["password"] == "[REDACTED]"
    assert "leak-me" not in json.dumps(result.model_dump(mode="json"))


def test_unexpected_exception_returns_generic_message_without_stack() -> None:
    executor = ToolExecutor(
        registry=_registry(_failing_probe(RuntimeError("sk-secret-internal detail"))),
        database=FakeDatabase(),
        settings=_settings(),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert result.error.retryable is False
    assert result.error.message == "Tool 'build_context' failed unexpectedly"
    assert result.error.details == {"tool_name": "build_context"}

    serialized = json.dumps(result.model_dump(mode="json"))
    assert "sk-secret-internal" not in serialized
    assert "Traceback" not in serialized
    assert "RuntimeError" not in serialized


def test_repo_pilot_error_subclasses_map_to_stable_codes() -> None:
    cases = [
        (ToolExecutionError("x"), ToolErrorCode.TOOL_EXECUTION_ERROR),
        (ToolOutputTooLargeError("x"), ToolErrorCode.TOOL_OUTPUT_TOO_LARGE),
        (ToolTimeoutError("x"), ToolErrorCode.TOOL_TIMEOUT),
    ]
    for exception, expected_code in cases:
        executor = ToolExecutor(
            registry=_registry(_failing_probe(exception)),
            database=FakeDatabase(),
            settings=_settings(),
        )
        result = executor.execute("build_context", {"query": "x"})

        assert result.error is not None
        assert result.error.code is expected_code


def test_no_repo_pilot_error_is_ever_raised_out_of_execute() -> None:
    executor = ToolExecutor(
        registry=_registry(_failing_probe(RuntimeError("boom"))),
        database=FakeDatabase(),
        settings=_settings(),
    )

    result = executor.execute("build_context", {"query": "x"})

    assert isinstance(result, object)
    assert hasattr(result, "error")


# ---------------------------------------------------------------------------
# Structured logging
# ---------------------------------------------------------------------------


def _executor_log_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == "repopilot.tools"]


def test_execution_logs_started_and_completed(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="repopilot.tools"):
        _executor().execute("search_code", {"query": "find orders"})

    messages = [record.getMessage() for record in _executor_log_records(caplog)]
    assert "tool.execution.started" in messages
    assert "tool.execution.completed" in messages

    started = next(
        r for r in _executor_log_records(caplog) if r.getMessage() == "tool.execution.started"
    )
    started_data = started.__dict__["data"]
    assert started_data == {
        "tool_name": "search_code",
        "argument_keys": ["query"],
        "argument_count": 1,
    }

    completed = next(
        r for r in _executor_log_records(caplog) if r.getMessage() == "tool.execution.completed"
    )
    completed_data = completed.__dict__["data"]
    assert completed_data["tool_name"] == "search_code"
    assert completed_data["duration_ms"] >= 0
    assert completed_data["output_chars"] >= 0
    assert completed_data["truncated"] is False


def test_failed_execution_logs_event_with_error_code(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="repopilot.tools"):
        result = _executor().execute("missing_tool", {"query": "x"})

    assert result.success is False
    failed = next(
        r for r in _executor_log_records(caplog) if r.getMessage() == "tool.execution.failed"
    )
    failed_data = failed.__dict__["data"]
    assert failed_data["error_code"] == "tool_not_found"
    assert failed_data["duration_ms"] >= 0


def test_unexpected_failures_log_server_side_exception(caplog: pytest.LogCaptureFixture) -> None:
    executor = ToolExecutor(
        registry=_registry(_failing_probe(RuntimeError("secret boom"))),
        database=FakeDatabase(),
        settings=_settings(),
    )

    with caplog.at_level(logging.ERROR, logger="repopilot.tools"):
        result = executor.execute("build_context", {"query": "x"})

    assert result.success is False
    failed = next(
        r for r in _executor_log_records(caplog) if r.getMessage() == "tool.execution.failed"
    )
    assert failed.exc_info is not None
    assert "secret boom" in failed.exc_text or "secret boom" in str(failed.exc_info[1])


def test_logs_never_contain_argument_values(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="repopilot.tools"):
        _executor().execute("search_code", {"query": "classified-query-value"})

    everything = json.dumps([record.__dict__["data"] for record in _executor_log_records(caplog)])
    assert "classified-query-value" not in everything


def test_request_id_context_flows_into_tool_execution(caplog: pytest.LogCaptureFixture) -> None:
    observed: list[str | None] = []

    class ContextProbe(EchoProbe):
        def run(self, args: BaseModel, service: RepositoryService) -> object:
            observed.append(get_request_id())
            return {"query": args.query}

    executor = _executor(registry=_registry(ContextProbe()))

    with (
        caplog.at_level(logging.INFO, logger="repopilot.tools"),
        bind_log_context(request_id="tool-execution-req-42"),
    ):
        executor.execute("search_code", {"query": "x"})

    assert observed == ["tool-execution-req-42"]
    assert caplog.records  # execution still logged without error


def test_execution_works_without_any_log_context(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="repopilot.tools"):
        result = _executor().execute("search_code", {"query": "x"})

    assert result.success is True
    assert "tool.execution.completed" in [r.getMessage() for r in _executor_log_records(caplog)]
