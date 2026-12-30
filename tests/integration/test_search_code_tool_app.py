"""Integration tests for the built-in search_code tool and its registration."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from app.api.dependencies import get_tool_executor
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import ToolPermissionDeniedError
from app.main import create_app
from app.repository.indexer import RepositoryIndexer
from app.tools.base import BaseTool
from app.tools.executor import ToolExecutor
from app.tools.policy import ToolPolicy
from app.tools.repository import build_repository_tool_registry
from app.tools.repository.search_code import SearchCodeArgs, SearchCodeTool
from app.tools.result import ToolErrorCode
from fastapi import FastAPI
from pydantic import BaseModel

pytestmark = pytest.mark.integration


SEARCHABLE_SOURCE = (
    '"""Order calculations."""\n'
    "\n"
    "def calculate_total(amount: float) -> float:\n"
    '    """Calculate the order total for a line item."""\n'
    "    return max(amount, 0.0)\n"
    "\n"
    "class OrderService:\n"
    "    def calculate(self, amount: float) -> float:\n"
    "        return calculate_total(amount)\n"
)


@dataclass
class SessionRecord:
    """Observed transaction-scope lifecycle for one executor call."""

    session: Any = None
    raised: bool = False
    exited: bool = False


class RecordingDatabase:
    """Delegate to a real DatabaseManager while recording session scopes."""

    def __init__(self, inner: DatabaseManager) -> None:
        self.inner = inner
        self.records: list[SessionRecord] = []

    @contextmanager
    def session_scope(self) -> Iterator[Any]:
        record = SessionRecord()
        self.records.append(record)
        try:
            with self.inner.session_scope() as session:
                record.session = session
                yield session
        except Exception:
            record.raised = True
            raise
        finally:
            record.exited = True


class FakeClock:
    """Controllable monotonic clock for deadline integration tests."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class AdvancingPolicy(ToolPolicy):
    """Policy double that consumes deadline time during authorization."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock

    def authorize(self, tool: object, context: object | None = None) -> None:
        super().authorize(tool, context)
        self._clock.advance(5.0)


class OffListProbe(BaseTool):
    """Valid read-only tool whose name is outside the allowlist."""

    name = "off_list_probe"
    description = "Probe outside the read-only allowlist."
    args_model = SearchCodeArgs

    def run(self, args: BaseModel, service: object) -> object:
        return {}


@pytest.fixture
def application(test_settings: Settings) -> Iterator[FastAPI]:
    app = create_app(test_settings)
    app.state.db.initialize()
    try:
        yield app
    finally:
        app.state.db.dispose()


def _index(app: FastAPI, root: Path) -> Any:
    return RepositoryIndexer(app.state.db).index_repository(str(root))


# ---------------------------------------------------------------------------
# Registry and policy integration
# ---------------------------------------------------------------------------


def test_default_application_registry_contains_builtin_tools(test_settings: Settings) -> None:
    app = create_app(test_settings)

    registry = app.state.tool_registry

    assert registry.is_frozen is True
    assert [tool.name for tool in registry.list_tools()] == [
        "build_context",
        "get_dependencies",
        "repository_summary",
        "search_code",
        "search_symbols",
    ]
    schemas = registry.export_tool_schemas()
    assert [schema["function"]["name"] for schema in schemas] == [
        "build_context",
        "get_dependencies",
        "repository_summary",
        "search_code",
        "search_symbols",
    ]


def test_repository_registry_factory_is_explicitly_unfrozen() -> None:
    registry = build_repository_tool_registry()

    assert registry.is_frozen is False
    assert registry.has_tool("search_code") is True


def test_policy_authorizes_the_registered_tool_and_denies_others() -> None:
    ToolPolicy().authorize(SearchCodeTool())

    with pytest.raises(ToolPermissionDeniedError):
        ToolPolicy().authorize(OffListProbe())


# ---------------------------------------------------------------------------
# Real end-to-end execution
# ---------------------------------------------------------------------------


def test_executor_runs_search_code_against_a_real_index(
    application: FastAPI,
    make_repo: object,
) -> None:
    root = make_repo({"orders.py": SEARCHABLE_SOURCE}, name="search_code_repo")
    indexed = _index(application, root)
    recording = RecordingDatabase(application.state.db)
    executor = ToolExecutor(
        registry=application.state.tool_registry,
        database=recording,
        settings=application.state.settings,
    )

    result = executor.execute(
        "search_code",
        {"repository_id": indexed.repository_id, "query": "calculate_total", "limit": 5},
    )

    assert result.success is True
    assert result.error is None
    assert isinstance(result.data, dict)
    assert result.data["repository_id"] == indexed.repository_id
    assert result.data["query"] == "calculate_total"
    assert result.data["total"] >= 1
    assert result.data["retrieval_mode"] == "keyword_only"
    assert result.data["semantic_status"]["available"] is False
    assert any(item["file_path"] == "orders.py" for item in result.data["results"])

    serialized = json.dumps(result.model_dump(mode="json"))
    assert str(root) not in serialized
    assert "Session" not in serialized
    record = recording.records[-1]
    assert record.exited is True
    assert record.raised is False
    assert record.session.get_transaction() is None


def test_registry_and_executor_dependency_are_wired(application: FastAPI) -> None:
    executor = get_tool_executor(
        application.state.tool_registry,
        application.state.db,
        application.state.settings,
    )

    assert application.state.tool_registry.get("search_code").name == "search_code"
    assert isinstance(executor, ToolExecutor)


def test_search_code_with_no_matches_is_a_successful_empty_result(
    application: FastAPI,
    make_repo: object,
) -> None:
    root = make_repo({"orders.py": SEARCHABLE_SOURCE}, name="search_code_empty")
    indexed = _index(application, root)
    executor = ToolExecutor(
        registry=application.state.tool_registry,
        database=application.state.db,
        settings=application.state.settings,
    )

    result = executor.execute(
        "search_code",
        {"repository_id": indexed.repository_id, "query": "no_such_identifier_anywhere"},
    )

    assert result.success is True
    assert result.data["total"] == 0
    assert result.data["results"] == []


# ---------------------------------------------------------------------------
# Error mapping and Session lifecycle
# ---------------------------------------------------------------------------


def test_validation_failure_happens_before_a_session_is_opened(application: FastAPI) -> None:
    recording = RecordingDatabase(application.state.db)
    executor = ToolExecutor(
        registry=application.state.tool_registry,
        database=recording,
        settings=application.state.settings,
    )

    result = executor.execute("search_code", {"repository_id": "repo-1", "query": "   "})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_VALIDATION_ERROR
    assert recording.records == []


def test_unknown_repository_maps_the_domain_error_and_closes_the_session(
    application: FastAPI,
) -> None:
    recording = RecordingDatabase(application.state.db)
    executor = ToolExecutor(
        registry=application.state.tool_registry,
        database=recording,
        settings=application.state.settings,
    )

    result = executor.execute(
        "search_code",
        {"repository_id": "missing-repository", "query": "calculate_total"},
    )

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert result.error.details["error_code"] == "repository_not_found"
    record = recording.records[-1]
    assert record.exited is True
    assert record.raised is True
    assert record.session.get_transaction() is None


def test_unexpected_service_failure_is_safely_mapped(
    application: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(
        self: object,
        repository_id: str,
        query: str,
        *,
        limit: int | None = None,
    ) -> None:
        raise RuntimeError("sk-do-not-leak")

    monkeypatch.setattr(
        "app.services.repository_service.RepositoryService.search",
        boom,
    )
    recording = RecordingDatabase(application.state.db)
    executor = ToolExecutor(
        registry=application.state.tool_registry,
        database=recording,
        settings=application.state.settings,
    )

    result = executor.execute(
        "search_code",
        {"repository_id": "repo-1", "query": "calculate_total"},
    )

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert result.error.message == "Tool 'search_code' failed unexpectedly"
    serialized = json.dumps(result.model_dump(mode="json"))
    assert "sk-do-not-leak" not in serialized
    assert "RuntimeError" not in serialized
    assert "Traceback" not in serialized
    record = recording.records[-1]
    assert record.exited is True
    assert record.raised is True
    assert record.session.get_transaction() is None


# ---------------------------------------------------------------------------
# Output and deadline limits
# ---------------------------------------------------------------------------


def test_oversized_search_output_is_structurally_truncated(
    test_settings: Settings,
    make_repo: object,
) -> None:
    settings = test_settings.model_copy(update={"tool_max_output_chars": 400})
    app = create_app(settings)
    app.state.db.initialize()
    try:
        source = (
            '"""Large module."""\n'
            "\n"
            "def calculate_total(amount: float) -> float:\n"
            '    """Calculate the order total."""\n'
            f"    padding = {'x' * 800!r}\n"
            "    return max(amount, 0.0) + len(padding) * 0\n"
        )
        root = make_repo({"large.py": source}, name="search_code_truncation")
        indexed = _index(app, root)
        executor = ToolExecutor(
            registry=app.state.tool_registry,
            database=app.state.db,
            settings=settings,
        )

        result = executor.execute(
            "search_code",
            {"repository_id": indexed.repository_id, "query": "calculate_total", "limit": 5},
        )

        assert result.success is True
        assert result.truncated is True
        assert len(json.dumps(result.data, ensure_ascii=False, separators=(",", ":"))) <= 400
    finally:
        app.state.db.dispose()


def test_deadline_is_checked_before_the_session_is_opened(test_settings: Settings) -> None:
    settings = test_settings.model_copy(update={"tool_timeout_seconds": 1.0})
    app = create_app(settings)
    app.state.db.initialize()
    try:
        recording = RecordingDatabase(app.state.db)
        clock = FakeClock()
        executor = ToolExecutor(
            registry=app.state.tool_registry,
            database=recording,
            settings=settings,
            policy=AdvancingPolicy(clock),
            clock=clock,
        )

        result = executor.execute(
            "search_code",
            {"repository_id": "repo-1", "query": "calculate_total"},
        )

        assert result.success is False
        assert result.error is not None
        assert result.error.code is ToolErrorCode.TOOL_TIMEOUT
        assert recording.records == []
    finally:
        app.state.db.dispose()
