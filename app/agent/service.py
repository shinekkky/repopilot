"""In-process agent task service.

Tasks are executed synchronously inside the calling process and stored only in
memory. After a process restart the in-memory task store is empty; no task,
result, or trace survives. This round intentionally does not introduce a
background task system or message queue.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from uuid import uuid4

from app.agent.models import (
    AgentExecutionResult,
    AgentExecutionTrace,
    AgentTask,
)
from app.agent.planner import MockPlanner, Planner
from app.agent.runtime import AgentRuntime
from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import AgentTaskNotFoundError
from app.tools.policy import ToolPolicy
from app.tools.registry import ToolRegistry

PlannerFactory = Callable[[], Planner]


class AgentService:
    """Submit agent tasks and retrieve their results and traces in-process."""

    def __init__(
        self,
        registry: ToolRegistry,
        database: DatabaseManager,
        settings: Settings,
        *,
        planner_factory: PlannerFactory | None = None,
        policy: ToolPolicy | None = None,
    ) -> None:
        self._registry = registry
        self._database = database
        self._settings = settings
        self._policy = policy
        # A fresh planner is built per task so stateful planners (MockPlanner)
        # never leak observations or script cursors across concurrent tasks.
        self._planner_factory = planner_factory if planner_factory is not None else MockPlanner
        self._tasks: dict[str, AgentTask] = {}
        self._traces: dict[str, AgentExecutionTrace] = {}
        self._lock = threading.Lock()

    def submit(self, task: str, *, repository_id: str | None = None) -> AgentExecutionResult:
        """Run one task to completion and store its result and trace."""

        task_id = uuid4().hex
        submitted = AgentTask(task_id=task_id, task=task, repository_id=repository_id)
        runtime = AgentRuntime(
            self._registry,
            self._database,
            self._settings,
            planner=self._planner_factory(),
            policy=self._policy,
        )
        trace = runtime.run(task, repository_id=repository_id, task_id=task_id)
        recorded = submitted.model_copy(
            update={
                "status": trace.status,
                "updated_at": trace.completed_at or trace.started_at,
            }
        )
        with self._lock:
            self._tasks[task_id] = recorded
            self._traces[task_id] = trace
        return trace.to_result()

    def get(self, task_id: str) -> AgentExecutionResult:
        """Return the summary result for a previously submitted task."""

        trace = self._lookup_trace(task_id)
        return trace.to_result()

    def get_trace(self, task_id: str) -> AgentExecutionTrace:
        """Return the full execution trace for a previously submitted task."""

        return self._lookup_trace(task_id)

    def _lookup_trace(self, task_id: str) -> AgentExecutionTrace:
        with self._lock:
            trace = self._traces.get(task_id)
        if trace is None:
            raise AgentTaskNotFoundError(
                "Agent task was not found",
                details={"task_id": task_id},
            )
        return trace
