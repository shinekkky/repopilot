"""Integration tests for tool execution against a real application and SQLite.

The probe tools below are test doubles defined in this file only. They reuse
whitelisted names because the read-only policy gates execution by name; they
are never registered into any production registry.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import pytest
from app.api.dependencies import get_tool_executor
from app.core.config import Settings
from app.main import create_app
from app.repository.models import Repository
from app.tools.base import BaseTool
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry
from app.tools.result import ToolErrorCode
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService


pytestmark = pytest.mark.integration


class RepositoryIdArgs(BaseModel):
    """Argument model shared by the integration probes."""

    repository_id: str = Field(min_length=1, description="Repository ID")


class RepositoryLookupTool(BaseTool):
    """Whitelisted probe reading repository metadata through the service."""

    name = "search_code"
    description = "Integration probe returning repository metadata."
    args_model = RepositoryIdArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        repository = service.get_repository(args.repository_id)
        return {"display_name": repository.display_name, "file_count": repository.file_count}


class CommitProbeTool(BaseTool):
    """Whitelisted probe writing one row to prove executor-side commit."""

    name = "search_symbols"
    description = "Integration probe that writes a row and commits."
    args_model = RepositoryIdArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        service.session.add(
            Repository(
                id=args.repository_id,
                root_path=f"root-{args.repository_id}",
                display_name="commit-probe",
            )
        )
        return {"repository_id": args.repository_id}


class RollbackProbeTool(BaseTool):
    """Whitelisted probe writing one row and then failing, proving rollback."""

    name = "get_dependencies"
    description = "Integration probe that writes a row and then fails."
    args_model = RepositoryIdArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        service.session.add(
            Repository(
                id=f"fail-{args.repository_id}",
                root_path=f"root-fail-{args.repository_id}",
                display_name="rollback-probe",
            )
        )
        raise RuntimeError("boom after write")


class UnexpectedErrorTool(BaseTool):
    """Whitelisted probe raising an unexpected exception with a fake secret."""

    name = "repository_summary"
    description = "Integration probe raising an unexpected error."
    args_model = RepositoryIdArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise RuntimeError("internal detail sk-do-not-leak")


class OffListProbeTool(BaseTool):
    """Valid probe whose name is outside the read-only allowlist."""

    name = "integration_off_list_probe"
    description = "Integration probe outside the read-only allowlist."
    args_model = RepositoryIdArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise NotImplementedError


SESSION_ARCHIVE: list[object] = []


class SessionIdentityTool(BaseTool):
    """Whitelisted probe reporting its scoped session identity.

    Captured sessions are retained for the whole test so their ``id()`` values
    cannot be recycled while later calls are still running.
    """

    name = "build_context"
    description = "Integration probe reporting its scoped session identity."
    args_model = RepositoryIdArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        SESSION_ARCHIVE.append(service.session)
        return {"session_id": id(service.session)}


PROBE_TOOLS: tuple[BaseTool, ...] = (
    RepositoryLookupTool(),
    CommitProbeTool(),
    RollbackProbeTool(),
    UnexpectedErrorTool(),
    OffListProbeTool(),
    SessionIdentityTool(),
)


@pytest.fixture
def executor_app(test_settings: Settings) -> Iterator[tuple[FastAPI, ToolExecutor]]:
    """Application with a frozen probe registry plus an initialized database."""

    registry = ToolRegistry()
    for probe_tool in PROBE_TOOLS:
        registry.register(probe_tool)
    application = create_app(test_settings, registry=registry)
    application.state.db.initialize()
    executor = get_tool_executor(
        application.state.tool_registry,
        application.state.db,
        application.state.settings,
    )
    try:
        yield application, executor
    finally:
        application.state.db.dispose()


def _repository_exists(application: FastAPI, repository_id: str) -> bool:
    with application.state.db.session_scope() as session:
        return session.get(Repository, repository_id) is not None


# ---------------------------------------------------------------------------
# Application wiring
# ---------------------------------------------------------------------------


def test_app_registry_and_executor_are_wired(test_settings: Settings) -> None:
    application = create_app(test_settings)

    registry = application.state.tool_registry
    first = get_tool_executor(registry, application.state.db, application.state.settings)
    second = get_tool_executor(registry, application.state.db, application.state.settings)

    assert registry.is_frozen is True
    assert isinstance(first, ToolExecutor)
    assert first is not second  # per-resolution executors


def test_injected_registry_reaches_the_executor(test_settings: Settings) -> None:
    registry = ToolRegistry()
    registry.register(RepositoryLookupTool())
    application = create_app(test_settings, registry=registry)
    application.state.db.initialize()
    try:
        assert application.state.tool_registry is registry
        executor = get_tool_executor(
            application.state.tool_registry,
            application.state.db,
            application.state.settings,
        )
        result = executor.execute("missing_tool", {"repository_id": "x"})
    finally:
        application.state.db.dispose()

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_NOT_FOUND
    assert result.error.details == {"tool_name": "missing_tool"}


def test_domain_error_from_service_preserves_its_code(
    executor_app: tuple[FastAPI, ToolExecutor],
) -> None:
    _application, executor = executor_app

    result = executor.execute("search_code", {"repository_id": "no-such-repository"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert result.error.message == "Repository was not found"
    assert result.error.details["error_code"] == "repository_not_found"


# ---------------------------------------------------------------------------
# Execution against a real indexed repository
# ---------------------------------------------------------------------------


def test_whitelisted_probe_reads_real_indexed_repository(
    executor_app: tuple[FastAPI, ToolExecutor],
    make_repo: object,
    index_repo: object,
) -> None:
    root = make_repo(
        {
            "orders.py": (
                '"""Order module."""\n'
                "\n"
                "def calculate_total(amount: float) -> float:\n"
                '    """Calculate order total."""\n'
                "    return max(amount, 0.0)\n"
            )
        },
        name="executor_repo",
    )
    indexed = index_repo(root)

    _application, executor = executor_app
    result = executor.execute("search_code", {"repository_id": indexed.repository_id})

    assert result.success is True
    assert result.error is None
    assert result.data is not None
    assert result.data["display_name"] == "executor_repo"
    assert result.data["file_count"] == 1


def test_off_list_tool_is_denied(
    executor_app: tuple[FastAPI, ToolExecutor],
) -> None:
    _application, executor = executor_app
    result = executor.execute("integration_off_list_probe", {"repository_id": "x"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_PERMISSION_DENIED


def test_invalid_arguments_return_validation_error(
    executor_app: tuple[FastAPI, ToolExecutor],
) -> None:
    _application, executor = executor_app
    result = executor.execute("search_code", {})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_VALIDATION_ERROR


def test_unknown_tool_returns_not_found(
    executor_app: tuple[FastAPI, ToolExecutor],
) -> None:
    _application, executor = executor_app
    result = executor.execute("missing_tool", {"repository_id": "x"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_NOT_FOUND


def test_unexpected_tool_error_does_not_leak_internals(
    executor_app: tuple[FastAPI, ToolExecutor],
) -> None:
    _application, executor = executor_app
    result = executor.execute("repository_summary", {"repository_id": "x"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert result.error.message == "Tool 'repository_summary' failed unexpectedly"

    serialized = json.dumps(result.model_dump(mode="json"))
    assert "sk-do-not-leak" not in serialized
    assert "Traceback" not in serialized
    assert "RuntimeError" not in serialized


# ---------------------------------------------------------------------------
# Real transaction behaviour
# ---------------------------------------------------------------------------


def test_successful_probe_commits_its_transaction(
    executor_app: tuple[FastAPI, ToolExecutor],
) -> None:
    application, executor = executor_app
    result = executor.execute("search_symbols", {"repository_id": "commit-probe-1"})

    assert result.success is True
    assert _repository_exists(application, "commit-probe-1") is True


def test_failing_probe_rolls_back_its_transaction(
    executor_app: tuple[FastAPI, ToolExecutor],
) -> None:
    application, executor = executor_app
    result = executor.execute("get_dependencies", {"repository_id": "rollback-probe-1"})

    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.TOOL_EXECUTION_ERROR
    assert _repository_exists(application, "fail-rollback-probe-1") is False


def test_sequential_calls_use_isolated_sessions(
    executor_app: tuple[FastAPI, ToolExecutor],
) -> None:
    _application, executor = executor_app
    first = executor.execute("build_context", {"repository_id": "iso-1"})
    second = executor.execute("build_context", {"repository_id": "iso-2"})

    assert first.success is True and second.success is True
    assert first.data is not None and second.data is not None
    assert first.data["session_id"] != second.data["session_id"]


def test_concurrent_calls_isolate_sessions_on_real_sqlite(
    executor_app: tuple[FastAPI, ToolExecutor],
) -> None:
    _application, executor = executor_app
    SESSION_ARCHIVE.clear()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda _: executor.execute("build_context", {"repository_id": "conc"}),
                range(8),
            )
        )

    assert all(result.success for result in results)
    session_ids = [result.data["session_id"] for result in results if result.data]
    assert len(session_ids) == 8
    assert len(set(session_ids)) == 8
    assert len(SESSION_ARCHIVE) == 8
    # Every archived session came from its own session_scope; closure itself is
    # guaranteed by DatabaseManager.session_scope and covered by the unit-level
    # FakeDatabase lifecycle tests.


# ---------------------------------------------------------------------------
# Original application behaviour
# ---------------------------------------------------------------------------


def test_original_api_still_works_alongside_the_executor(client: TestClient) -> None:
    live = client.get("/api/v1/health/live")
    ready = client.get("/api/v1/health/ready")
    missing = client.get("/api/v1/repositories/missing")

    assert live.status_code == 200
    assert ready.status_code == 200
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "repository_not_found"
    assert client.app.state.tool_registry.is_frozen is True  # type: ignore[attr-defined]


def test_executor_usage_does_not_change_scan_response(
    executor_app: tuple[FastAPI, ToolExecutor],
    make_repo: object,
    index_repo: object,
) -> None:
    application, executor = executor_app
    root = make_repo({"app.py": "x = 1\n"}, name="scan_after_exec")
    indexed = index_repo(root)

    executor.execute("search_code", {"repository_id": indexed.repository_id})

    with application.state.db.session_scope() as session:
        repository = session.get(Repository, indexed.repository_id)
        assert repository is not None
        assert repository.file_count == 1
        assert repository.index_version == indexed.index_version
