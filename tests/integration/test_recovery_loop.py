"""Integration tests for the bounded, approval-gated recovery loop."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from typing import Any

import pytest
from app.agent.models import AgentAction, AgentActionType, AgentContext
from app.agent.planner import parse_action
from app.core.config import Settings
from app.core.exceptions import RecoveryStateError
from app.main import create_app
from app.patch.service import PatchService
from app.repository.indexer import RepositoryIndexer
from app.testing.recovery import RecoveryService
from app.testing.service import TestingService
from app.tools.result import ToolResult
from app.workspace.service import WorkspaceService
from fastapi import FastAPI

pytestmark = pytest.mark.integration

CALC = "def add(a, b):\n    return a + b\n"
CALC_BUGGY = "def add(a, b):\n    return a + b + 1\n"
TEST = "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"


class SinglePatchPlanner:
    """Emits one create_patch action, then a final answer."""

    def __init__(self, workspace_id: str, target: str, content: str | None) -> None:
        self.workspace_id = workspace_id
        self.target = target
        self.content = content
        self._emitted = False

    def observe(self, result: ToolResult) -> None:
        del result

    def parse_action(self, response: object, *, available_tools: Any = None) -> AgentAction:
        return parse_action(response, available_tools=available_tools)

    def plan(
        self, task: str, context: AgentContext, available_tools: Sequence[dict[str, Any]]
    ) -> AgentAction:
        del task, context, available_tools
        if not self._emitted and self.content is not None:
            self._emitted = True
            return AgentAction(
                type=AgentActionType.TOOL_CALL,
                tool_name="create_patch",
                arguments={
                    "workspace_id": self.workspace_id,
                    "description": "recovery round",
                    "changes": [
                        {"operation": "modify", "path": self.target, "content": self.content}
                    ],
                },
            )
        return AgentAction(type=AgentActionType.FINAL_ANSWER, content="proposed")


def _factory(workspace_id: str, target: str, contents: list[str]) -> Callable[[], object]:
    queue = list(contents)

    def make() -> object:
        content = queue.pop(0) if queue else None
        return SinglePatchPlanner(workspace_id, target, content)

    return make


@pytest.fixture
def application(test_settings: Settings) -> Iterator[FastAPI]:
    app = create_app(test_settings)
    app.state.db.initialize()
    try:
        yield app
    finally:
        app.state.db.dispose()


@pytest.fixture
def workspace(application: FastAPI, make_repo: object) -> str:
    root = make_repo({"calc.py": CALC, "test_calc.py": TEST}, name="recovery_repo")
    repository_id = (
        RepositoryIndexer(application.state.db).index_repository(str(root)).repository_id
    )
    with application.state.db.session_scope() as session:
        return (
            WorkspaceService(session, application.state.db, application.state.settings)
            .create(repository_id)
            .workspace_id
        )


def _start(
    application: FastAPI,
    runner: object,
    task: str,
    workspace_id: str,
    factory: Callable[[], object],
    max_rounds: int | None = None,
) -> dict:
    with application.state.db.session_scope() as session:
        testing = TestingService(
            session, application.state.db, application.state.settings, runner=runner
        )
        recovery = RecoveryService(
            session,
            application.state.db,
            application.state.settings,
            testing_service=testing,
            planner_factory=factory,
        )
        return recovery.start(task, workspace_id, max_rounds=max_rounds).model_dump()


def _advance(
    application: FastAPI, runner: object, session_id: str, factory: Callable[[], object]
) -> dict:
    with application.state.db.session_scope() as session:
        testing = TestingService(
            session, application.state.db, application.state.settings, runner=runner
        )
        recovery = RecoveryService(
            session,
            application.state.db,
            application.state.settings,
            testing_service=testing,
            planner_factory=factory,
        )
        return recovery.advance(session_id).model_dump()


def _approve_and_apply(application: FastAPI, patch_id: str) -> None:
    with application.state.db.session_scope() as session:
        service = PatchService(session, application.state.db, application.state.settings)
        service.approve(patch_id)
        assert service.apply(patch_id).status == "applied"


def test_recovery_loop_fixes_a_failing_test(
    application: FastAPI,
    workspace: str,
    local_runner: object,
) -> None:
    factory = _factory(workspace, "calc.py", [CALC_BUGGY, CALC])

    started = _start(application, local_runner, "change calc", workspace, factory)
    assert started["status"] == "awaiting_approval"
    patch1 = started["current_patch_id"]
    assert patch1 is not None

    # The patch is pending; advancing before approval/apply is refused.
    with pytest.raises(RecoveryStateError):
        _advance(application, local_runner, started["session_id"], factory)

    _approve_and_apply(application, patch1)
    round2 = _advance(application, local_runner, started["session_id"], factory)

    assert round2["status"] == "awaiting_approval"
    assert round2["round"] == 2
    patch2 = round2["current_patch_id"]
    assert patch2 is not None
    assert patch2 != patch1

    _approve_and_apply(application, patch2)
    finished = _advance(application, local_runner, started["session_id"], factory)

    assert finished["status"] == "completed"
    assert finished["round"] == 2
    assert "passed" in (finished["final_report"] or "")


def test_recovery_loop_stops_at_max_rounds(
    application: FastAPI,
    workspace: str,
    local_runner: object,
) -> None:
    # Always propose the buggy version, so the test never passes.
    factory = _factory(workspace, "calc.py", [CALC_BUGGY, CALC_BUGGY])

    started = _start(application, local_runner, "never fix", workspace, factory, max_rounds=2)
    _approve_and_apply(application, started["current_patch_id"])

    round2 = _advance(application, local_runner, started["session_id"], factory)
    _approve_and_apply(application, round2["current_patch_id"])

    exhausted = _advance(application, local_runner, started["session_id"], factory)

    assert exhausted["status"] == "exhausted"
    assert exhausted["round"] == 2


def test_recovery_stops_on_sandbox_unavailable(
    application: FastAPI,
    workspace: str,
) -> None:
    # No injected runner: the default sandbox executor returns SANDBOX_UNAVAILABLE
    # (testing_execution_enabled=False and no Docker). The loop must terminate
    # instead of proposing another fix.
    factory = _factory(workspace, "calc.py", [CALC_BUGGY, CALC])

    with application.state.db.session_scope() as session:
        recovery = RecoveryService(
            session, application.state.db, application.state.settings, planner_factory=factory
        )
        started = recovery.start("fix", workspace).model_dump()

    _approve_and_apply(application, started["current_patch_id"])

    with application.state.db.session_scope() as session:
        recovery = RecoveryService(
            session, application.state.db, application.state.settings, planner_factory=factory
        )
        result = recovery.advance(started["session_id"]).model_dump()

    assert result["status"] == "error"
    assert "sandbox_unavailable" in (result["final_report"] or "")
    assert result["round"] == 1
