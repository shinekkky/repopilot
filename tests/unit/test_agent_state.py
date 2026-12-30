"""Unit tests for the agent state machine."""

from __future__ import annotations

import pytest
from app.agent.models import AgentTaskStatus
from app.agent.state import AgentStateMachine
from app.core.exceptions import AgentStateError

pytestmark = pytest.mark.unit


def test_initial_state_is_pending() -> None:
    machine = AgentStateMachine()

    assert machine.state is AgentTaskStatus.PENDING
    assert machine.is_terminal is False
    assert machine.history == ()


def test_legal_transition_records_history() -> None:
    machine = AgentStateMachine()

    transition = machine.transition(AgentTaskStatus.PLANNING, "task started")

    assert machine.state is AgentTaskStatus.PLANNING
    assert transition.previous_state is AgentTaskStatus.PENDING
    assert transition.current_state is AgentTaskStatus.PLANNING
    assert transition.timestamp is not None
    assert transition.reason == "task started"
    assert len(machine.history) == 1


@pytest.mark.parametrize(
    ("source", "target"),
    [
        (AgentTaskStatus.PENDING, AgentTaskStatus.PLANNING),
        (AgentTaskStatus.PENDING, AgentTaskStatus.CANCELLED),
        (AgentTaskStatus.PLANNING, AgentTaskStatus.RUNNING),
        (AgentTaskStatus.PLANNING, AgentTaskStatus.COMPLETED),
        (AgentTaskStatus.PLANNING, AgentTaskStatus.FAILED),
        (AgentTaskStatus.RUNNING, AgentTaskStatus.PLANNING),
        (AgentTaskStatus.RUNNING, AgentTaskStatus.FAILED),
        (AgentTaskStatus.RUNNING, AgentTaskStatus.CANCELLED),
    ],
)
def test_legal_transitions(source: AgentTaskStatus, target: AgentTaskStatus) -> None:
    machine = AgentStateMachine(initial=source)

    machine.transition(target, "legal")

    assert machine.state is target


@pytest.mark.parametrize(
    ("source", "target"),
    [
        (AgentTaskStatus.PENDING, AgentTaskStatus.RUNNING),
        (AgentTaskStatus.PENDING, AgentTaskStatus.COMPLETED),
        (AgentTaskStatus.PENDING, AgentTaskStatus.FAILED),
        (AgentTaskStatus.PLANNING, AgentTaskStatus.PENDING),
        (AgentTaskStatus.RUNNING, AgentTaskStatus.COMPLETED),
        (AgentTaskStatus.COMPLETED, AgentTaskStatus.PLANNING),
        (AgentTaskStatus.FAILED, AgentTaskStatus.PLANNING),
        (AgentTaskStatus.CANCELLED, AgentTaskStatus.PLANNING),
    ],
)
def test_illegal_transition_raises_stable_error(
    source: AgentTaskStatus,
    target: AgentTaskStatus,
) -> None:
    machine = AgentStateMachine(initial=source)

    with pytest.raises(AgentStateError, match="Illegal state transition") as exc_info:
        machine.transition(target, "illegal")

    assert exc_info.value.code == "agent_state_error"
    assert machine.state is source  # state unchanged
    assert machine.history == ()


def test_non_enum_target_is_rejected() -> None:
    machine = AgentStateMachine()

    with pytest.raises(AgentStateError, match="AgentTaskStatus"):
        machine.transition("planning", "bad target")  # type: ignore[arg-type]


def test_terminal_states_have_no_outgoing_edges() -> None:
    for terminal in (
        AgentTaskStatus.COMPLETED,
        AgentTaskStatus.FAILED,
        AgentTaskStatus.CANCELLED,
    ):
        machine = AgentStateMachine(initial=terminal)
        assert machine.is_terminal is True
        with pytest.raises(AgentStateError):
            machine.transition(AgentTaskStatus.PLANNING, "reopen")
