"""Bounded, approval-gated test-fix recovery loop.

The recovery loop coordinates the existing agent, patch, and test services into
a controlled cycle: propose a fix, wait for user approval, apply, run tests,
analyze, and either finish or propose another fix. It never approves or applies
a patch itself and never runs the repository on the host.
"""

from __future__ import annotations

from collections.abc import Callable
from uuid import uuid4

from sqlalchemy.orm import Session

from app.agent.planner import Planner
from app.agent.runtime import AgentRuntime
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import ConfigurationError, RecoveryStateError
from app.patch.service import PatchService
from app.testing.models import (
    RecoverySession,
    RecoverySessionRecord,
    RecoveryStatus,
    TestFramework,
)
from app.testing.service import TestingService
from app.tools.factory import build_agent_tool_registry

PlannerFactory = Callable[[], Planner]


class RecoveryService:
    """Orchestrate the fix → test → analyze → fix cycle with user approval."""

    def __init__(
        self,
        session: Session,
        database: DatabaseManager,
        settings: Settings,
        *,
        testing_service: TestingService | None = None,
        planner_factory: PlannerFactory | None = None,
    ) -> None:
        self.session = session
        self.database = database
        self.settings = settings
        self._testing = (
            testing_service
            if testing_service is not None
            else TestingService(session, database, settings)
        )
        self._planner_factory = planner_factory
        self._patch = PatchService(session, database, settings)

    def start(
        self,
        task: str,
        workspace_id: str,
        *,
        max_rounds: int | None = None,
        planner_factory: PlannerFactory | None = None,
    ) -> RecoverySessionRecord:
        """Create a recovery session and propose the first fix patch."""

        resolved_rounds = max_rounds or self.settings.recovery_max_rounds
        session_row = RecoverySession(
            id=uuid4().hex,
            workspace_id=workspace_id,
            task=task,
            status=RecoveryStatus.AWAITING_APPROVAL,
            round=1,
            max_rounds=resolved_rounds,
        )
        self.session.add(session_row)
        # Commit before running the agent: the agent opens its own session_scope,
        # and SQLite would otherwise deadlock on our still-open transaction.
        self.session.commit()

        patch_id = self._propose(task, workspace_id, planner_factory)
        session_row.current_patch_id = patch_id
        self.session.commit()
        return _session_record(session_row)

    def advance(self, session_id: str) -> RecoverySessionRecord:
        """Run tests for the current applied patch and advance the loop."""

        session_row = self._get_row(session_id)
        if session_row.status == RecoveryStatus.COMPLETED.value:
            return _session_record(session_row)
        if session_row.status == RecoveryStatus.EXHAUSTED.value:
            return _session_record(session_row)
        if session_row.status != RecoveryStatus.AWAITING_APPROVAL.value:
            raise RecoveryStateError(f"Recovery session is in status '{session_row.status}'")

        patch_id = session_row.current_patch_id
        if not patch_id:
            raise RecoveryStateError("Recovery session has no current patch")
        patch = self._patch.get(patch_id)
        if patch.status != "applied":
            raise RecoveryStateError(
                "The current patch must be approved and applied before advancing",
                details={"patch_status": patch.status},
            )

        framework = self._detect_framework(session_row.workspace_id)
        run = self._testing.run(
            session_row.workspace_id,
            framework,
            patch_id=patch_id,
            task_id=session_row.id,
        )
        session_row.current_run_id = run.run_id

        if run.status == "passed":
            session_row.status = RecoveryStatus.COMPLETED
            session_row.final_report = (
                f"Tests passed after {session_row.round} round(s): {run.failure_summary or ''}"
            ).strip()
            self.session.commit()
            return _session_record(session_row)

        # An unavailable sandbox or an execution error means tests cannot be
        # validated at all; proposing another fix would be pointless and could
        # falsely imply progress. Terminate the loop.
        if run.status in ("sandbox_unavailable", "error"):
            session_row.status = RecoveryStatus.ERROR
            session_row.final_report = f"Recovery stopped: test run status '{run.status}'"
            self.session.commit()
            return _session_record(session_row)

        if session_row.round >= session_row.max_rounds:
            session_row.status = RecoveryStatus.EXHAUSTED
            session_row.final_report = (
                f"Recovery stopped after {session_row.round} round(s); "
                f"last run status: {run.status}"
            )
            self.session.commit()
            return _session_record(session_row)

        session_row.round += 1
        # Commit the test run and round bump before running the agent, which opens
        # its own session_scope and would otherwise collide with our transaction.
        self.session.commit()
        next_task = (
            f"{session_row.task}\n\nPrevious test run failed: {run.failure_summary or run.status}"
        )
        next_patch_id = self._propose(next_task, session_row.workspace_id, None)
        session_row.current_patch_id = next_patch_id
        session_row.status = RecoveryStatus.AWAITING_APPROVAL
        self.session.commit()
        return _session_record(session_row)

    def get(self, session_id: str) -> RecoverySessionRecord:
        """Return a recovery session's metadata."""

        return _session_record(self._get_row(session_id))

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _get_row(self, session_id: str) -> RecoverySession:
        row = self.session.get(RecoverySession, session_id)
        if row is None:
            raise RecoveryStateError("Recovery session was not found")
        return row

    def _propose(
        self,
        task: str,
        workspace_id: str,
        planner_factory: PlannerFactory | None,
    ) -> str:
        factory = planner_factory or self._planner_factory
        if factory is None:
            raise ConfigurationError(
                "The recovery loop requires a planner factory; no planner can fabricate a real fix."
            )
        registry = build_agent_tool_registry()
        registry.freeze()
        runtime = AgentRuntime(registry, self.database, self.settings, planner=factory())
        trace = runtime.run(task)
        for step in trace.steps:
            result = step.tool_result
            if result is None or not result.success or result.data is None:
                continue
            if result.tool_name == "create_patch":
                patch_id = result.data.get("patch_id")
                if patch_id:
                    return str(patch_id)
        raise RecoveryStateError("The planner did not propose a patch")

    def _detect_framework(self, workspace_id: str) -> TestFramework:
        framework = self._testing.discover(workspace_id).framework
        return framework if framework is not None else TestFramework.PYTEST


def _session_record(session_row: RecoverySession) -> RecoverySessionRecord:
    return RecoverySessionRecord(
        session_id=session_row.id,
        workspace_id=session_row.workspace_id,
        task=session_row.task,
        status=session_row.status,
        round=session_row.round,
        max_rounds=session_row.max_rounds,
        current_patch_id=session_row.current_patch_id,
        current_run_id=session_row.current_run_id,
        final_report=session_row.final_report,
        created_at=session_row.created_at,
        updated_at=session_row.updated_at,
    )
