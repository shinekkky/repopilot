"""Agent-runtime integration for the workspace + patch workflow.

The agent may create isolated workspaces and patch proposals, but it must never
be able to approve, apply, or roll back a patch on its own.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from app.agent.models import AgentAction, AgentActionType, AgentContext
from app.agent.planner import parse_action
from app.agent.runtime import AgentRuntime
from app.core.config import Settings
from app.main import create_app
from app.patch.models import PatchChangeInput, PatchOperation
from app.patch.service import PatchService
from app.repository.indexer import RepositoryIndexer
from app.tools.factory import build_agent_tool_registry
from app.tools.result import ToolErrorCode, ToolResult
from fastapi import FastAPI

pytestmark = pytest.mark.integration

SOURCE = "def total(amount: int) -> int:\n    return max(amount, 0)\n"


@pytest.fixture
def application(test_settings: Settings) -> Iterator[FastAPI]:
    app = create_app(test_settings)
    app.state.db.initialize()
    try:
        yield app
    finally:
        app.state.db.dispose()


@pytest.fixture
def indexed(application: FastAPI, make_repo: object) -> tuple[str, Path]:
    root = make_repo({"orders.py": SOURCE}, name="agent_ws_repo")
    repository_id = (
        RepositoryIndexer(application.state.db).index_repository(str(root)).repository_id
    )
    return repository_id, root


def _registry() -> object:
    registry = build_agent_tool_registry()
    registry.freeze()
    return registry


def test_agent_cannot_approve_or_apply(application: FastAPI, indexed: tuple[str, Path]) -> None:
    repository_id, _root = indexed
    with application.state.db.session_scope() as session:
        from app.workspace.service import WorkspaceService

        workspace_id = (
            WorkspaceService(session, application.state.db, application.state.settings)
            .create(repository_id)
            .workspace_id
        )
        patch_id = (
            PatchService(session, application.state.db, application.state.settings)
            .create(
                workspace_id,
                "proposal",
                [
                    PatchChangeInput(
                        operation=PatchOperation.MODIFY, path="orders.py", content="x = 1\n"
                    )
                ],
            )
            .patch_id
        )

    script = [
        AgentAction(
            type=AgentActionType.TOOL_CALL,
            tool_name="approve_patch",
            arguments={"patch_id": patch_id},
        ),
        AgentAction(
            type=AgentActionType.TOOL_CALL,
            tool_name="apply_patch",
            arguments={"patch_id": patch_id},
        ),
        AgentAction(type=AgentActionType.FINAL_ANSWER, content="done"),
    ]
    from app.agent.planner import MockPlanner

    trace = AgentRuntime(
        _registry(),  # type: ignore[arg-type]
        application.state.db,
        application.state.settings,
        planner=MockPlanner(script=script),
    ).run("approve and apply", repository_id=repository_id)

    assert trace.status.value == "completed"
    denied = [step.tool_result for step in trace.steps if step.tool_result is not None]
    assert len(denied) == 2
    assert all(result.success is False for result in denied)
    assert all(
        result.error is not None and result.error.code is ToolErrorCode.TOOL_PERMISSION_DENIED
        for result in denied
    )

    # The patch was never approved or applied.
    with application.state.db.session_scope() as session:
        record = PatchService(session, application.state.db, application.state.settings).get(
            patch_id
        )
        assert record.status == "pending_approval"


class WorkflowPlanner:
    """A deterministic planner that chains create_workspace -> create_patch."""

    def __init__(self, repository_id: str, changes: list[PatchChangeInput]) -> None:
        self.repository_id = repository_id
        self.changes = changes
        self.workspace_id: str | None = None
        self.patch_id: str | None = None
        self._step = 0

    def observe(self, result: ToolResult) -> None:
        if result.success and result.data is not None:
            if result.tool_name == "create_workspace":
                self.workspace_id = result.data["workspace_id"]
            elif result.tool_name == "create_patch":
                self.patch_id = result.data["patch_id"]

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
        del task, context, available_tools
        if self._step == 0:
            self._step += 1
            return AgentAction(
                type=AgentActionType.TOOL_CALL,
                tool_name="create_workspace",
                arguments={"repository_id": self.repository_id},
            )
        if self._step == 1:
            self._step += 1
            return AgentAction(
                type=AgentActionType.TOOL_CALL,
                tool_name="create_patch",
                arguments={
                    "workspace_id": self.workspace_id,
                    "description": "agent proposal",
                    "changes": [change.model_dump(mode="json") for change in self.changes],
                },
            )
        return AgentAction(
            type=AgentActionType.FINAL_ANSWER,
            content=f"Proposed patch {self.patch_id} in workspace {self.workspace_id}",
        )


def test_agent_can_propose_and_user_applies(
    application: FastAPI, indexed: tuple[str, Path]
) -> None:
    repository_id, root = indexed
    changes = [
        PatchChangeInput(operation=PatchOperation.MODIFY, path="orders.py", content="x = 42\n")
    ]

    trace = AgentRuntime(
        _registry(),  # type: ignore[arg-type]
        application.state.db,
        application.state.settings,
        planner=WorkflowPlanner(repository_id, changes),
    ).run("make a change", repository_id=repository_id)

    assert trace.status.value == "completed"
    patch_id = None
    workspace_id = None
    for step in trace.steps:
        result = step.tool_result
        if result is None or not result.success:
            continue
        if result.tool_name == "create_patch":
            patch_id = result.data["patch_id"]
            workspace_id = result.data["workspace_id"]
    assert patch_id is not None
    assert workspace_id is not None

    # The user approves and applies; the agent never could.
    with application.state.db.session_scope() as session:
        service = PatchService(session, application.state.db, application.state.settings)
        service.approve(patch_id)
        assert service.apply(patch_id).status == "applied"

    workspace_dir = application.state.settings.workspace_root / workspace_id
    assert (workspace_dir / "orders.py").read_text(encoding="utf-8") == "x = 42\n"
    assert (root / "orders.py").read_text(encoding="utf-8") == SOURCE
