"""Explicit agent task state machine with validated transitions.

The state machine is the single source of truth for task status. Every change
records the previous state, the new state, a UTC timestamp, and a short reason.
Illegal transitions raise a stable :class:`AgentStateError` instead of silently
corrupting the task status.
"""

from __future__ import annotations

from app.agent.models import AgentTaskStatus, StateTransition, utc_now
from app.core.exceptions import AgentStateError

#: Legal transitions keyed by current state. Terminal states have no outgoing
#: edges, so a completed/failed/cancelled task can never be re-opened.
_TRANSITIONS: dict[AgentTaskStatus, frozenset[AgentTaskStatus]] = {
    AgentTaskStatus.PENDING: frozenset({AgentTaskStatus.PLANNING, AgentTaskStatus.CANCELLED}),
    AgentTaskStatus.PLANNING: frozenset(
        {
            AgentTaskStatus.RUNNING,
            AgentTaskStatus.COMPLETED,
            AgentTaskStatus.FAILED,
            AgentTaskStatus.CANCELLED,
        }
    ),
    AgentTaskStatus.RUNNING: frozenset(
        {
            AgentTaskStatus.PLANNING,
            AgentTaskStatus.FAILED,
            AgentTaskStatus.CANCELLED,
        }
    ),
    AgentTaskStatus.COMPLETED: frozenset(),
    AgentTaskStatus.FAILED: frozenset(),
    AgentTaskStatus.CANCELLED: frozenset(),
}


class AgentStateMachine:
    """Track and validate the lifecycle state of one agent task."""

    def __init__(self, initial: AgentTaskStatus = AgentTaskStatus.PENDING) -> None:
        self._state = initial
        self._history: list[StateTransition] = []

    @property
    def state(self) -> AgentTaskStatus:
        """Return the current state."""

        return self._state

    @property
    def history(self) -> tuple[StateTransition, ...]:
        """Return the recorded transitions in order."""

        return tuple(self._history)

    @property
    def is_terminal(self) -> bool:
        """Return whether the machine is in a terminal state."""

        return not _TRANSITIONS[self._state]

    def transition(self, target: AgentTaskStatus, reason: str) -> StateTransition:
        """Move to ``target`` and record the transition, or raise.

        ``target`` must be a valid :class:`AgentTaskStatus`; any other value is
        rejected before the transition map is consulted.
        """

        if not isinstance(target, AgentTaskStatus):
            raise AgentStateError(
                "Target state must be an AgentTaskStatus value",
                details={"current_state": self._state.value, "target": repr(target)},
            )
        if target not in _TRANSITIONS[self._state]:
            raise AgentStateError(
                f"Illegal state transition: {self._state.value} -> {target.value}",
                details={
                    "previous_state": self._state.value,
                    "current_state": target.value,
                    "reason": reason,
                },
            )
        transition = StateTransition(
            previous_state=self._state,
            current_state=target,
            timestamp=utc_now(),
            reason=reason,
        )
        self._state = target
        self._history.append(transition)
        return transition
