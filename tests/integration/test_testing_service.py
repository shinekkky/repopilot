"""Integration tests for the testing service against a real filesystem and SQLite."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from app.core.config import Settings
from app.core.exceptions import InvalidInputError, TestRunStateError
from app.main import create_app
from app.repository.indexer import RepositoryIndexer
from app.testing.models import TestFramework, TestRunStatus
from app.testing.service import TestingService
from app.workspace.service import WorkspaceService
from fastapi import FastAPI

pytestmark = pytest.mark.integration


@pytest.fixture
def application(test_settings: Settings) -> Iterator[FastAPI]:
    app = create_app(test_settings)
    app.state.db.initialize()
    try:
        yield app
    finally:
        app.state.db.dispose()


@pytest.fixture
def indexed(application: FastAPI, make_repo: object) -> tuple[str, str]:
    root = make_repo(
        {
            "tests/test_math.py": "def test_add():\n    assert 1 + 1 == 2\n",
            "src/app.py": "x = 1\n",
        },
        name="testing_repo",
    )
    repository_id = (
        RepositoryIndexer(application.state.db).index_repository(str(root)).repository_id
    )
    with application.state.db.session_scope() as session:
        workspace_id = (
            WorkspaceService(session, application.state.db, application.state.settings)
            .create(repository_id)
            .workspace_id
        )
    return workspace_id, repository_id


def test_discover_detects_pytest(application: FastAPI, indexed: tuple[str, str]) -> None:
    workspace_id, _repo = indexed

    with application.state.db.session_scope() as session:
        service = TestingService(session, application.state.db, application.state.settings)
        report = service.discover(workspace_id)

    assert report.framework is TestFramework.PYTEST
    assert "tests/test_math.py" in report.test_files
    assert any(candidate["name"] == "test_add" for candidate in report.test_candidates)


def test_run_without_sandbox_returns_unavailable(
    application: FastAPI, indexed: tuple[str, str]
) -> None:
    workspace_id, _repo = indexed
    # test_settings defaults testing_execution_enabled=False, so no Docker is even attempted.

    with application.state.db.session_scope() as session:
        service = TestingService(session, application.state.db, application.state.settings)
        record = service.run(workspace_id, TestFramework.PYTEST)

    assert record.status == TestRunStatus.SANDBOX_UNAVAILABLE.value
    assert record.error is not None


def test_run_with_local_runner_passes(
    application: FastAPI, indexed: tuple[str, str], local_runner: object
) -> None:
    workspace_id, _repo = indexed

    with application.state.db.session_scope() as session:
        service = TestingService(
            session, application.state.db, application.state.settings, runner=local_runner
        )
        record = service.run(workspace_id, TestFramework.PYTEST)
        run_id = record.run_id

    assert record.status == TestRunStatus.PASSED.value
    assert record.exit_code == 0

    with application.state.db.session_scope() as session:
        service = TestingService(session, application.state.db, application.state.settings)
        assert service.get(run_id).status == TestRunStatus.PASSED.value
        logs = service.get_logs(run_id)
        assert "1 passed" in logs.stdout
        report = service.analyze(run_id)
        assert report.passed == 1


def test_run_persists_and_lists(
    application: FastAPI, indexed: tuple[str, str], local_runner: object
) -> None:
    workspace_id, _repo = indexed

    with application.state.db.session_scope() as session:
        service = TestingService(
            session, application.state.db, application.state.settings, runner=local_runner
        )
        service.run(workspace_id, TestFramework.PYTEST)

    with application.state.db.session_scope() as session:
        service = TestingService(session, application.state.db, application.state.settings)
        runs, total = service.list(workspace_id=workspace_id)
        assert total == 1
        assert runs[0].status == TestRunStatus.PASSED.value


def test_run_rejects_shell_injection_target(application: FastAPI, indexed: tuple[str, str]) -> None:
    workspace_id, _repo = indexed

    with application.state.db.session_scope() as session:
        service = TestingService(session, application.state.db, application.state.settings)
        with pytest.raises(InvalidInputError):
            service.run(workspace_id, TestFramework.PYTEST, mode="file", target="tests; rm -rf /")


def test_run_rejects_path_traversal_target(application: FastAPI, indexed: tuple[str, str]) -> None:
    workspace_id, _repo = indexed

    with application.state.db.session_scope() as session:
        service = TestingService(session, application.state.db, application.state.settings)
        with pytest.raises(InvalidInputError):
            service.run(workspace_id, TestFramework.PYTEST, mode="file", target="../outside.py")


def test_cancel_completed_run_fails(
    application: FastAPI, indexed: tuple[str, str], local_runner: object
) -> None:
    workspace_id, _repo = indexed

    with application.state.db.session_scope() as session:
        service = TestingService(
            session, application.state.db, application.state.settings, runner=local_runner
        )
        run_id = service.run(workspace_id, TestFramework.PYTEST).run_id

    with application.state.db.session_scope() as session:
        service = TestingService(session, application.state.db, application.state.settings)
        with pytest.raises(TestRunStateError):
            service.cancel(run_id)
