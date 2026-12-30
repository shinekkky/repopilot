"""Unit tests for the MockPlanner and the shared action parser."""

from __future__ import annotations

import pytest
from app.agent.models import AgentAction, AgentActionType, AgentContext
from app.agent.planner import MockPlanner, parse_action
from app.core.exceptions import AgentPlanningError

pytestmark = pytest.mark.unit


def _context(repository_id: str | None = "repo-1") -> AgentContext:
    return AgentContext(task="find calculate", repository_id=repository_id, tool_schemas=())


def _tool_schemas(names: tuple[str, ...]) -> tuple[dict[str, object], ...]:
    return tuple(
        {"type": "function", "function": {"name": name, "description": "d", "parameters": {}}}
        for name in names
    )


# ---------------------------------------------------------------------------
# parse_action
# ---------------------------------------------------------------------------


def test_parse_tool_call_action() -> None:
    action = parse_action(
        {"type": "tool_call", "tool_name": "search_code", "arguments": {"query": "x"}}
    )

    assert action.type is AgentActionType.TOOL_CALL
    assert action.tool_name == "search_code"
    assert action.arguments == {"query": "x"}


def test_parse_final_answer_action() -> None:
    action = parse_action({"type": "final_answer", "content": "the answer"})

    assert action.type is AgentActionType.FINAL_ANSWER
    assert action.content == "the answer"


def test_parse_json_string_response() -> None:
    action = parse_action('{"type": "final_answer", "content": "done"}')

    assert action.type is AgentActionType.FINAL_ANSWER
    assert action.content == "done"


def test_parse_invalid_json_raises_planning_error() -> None:
    with pytest.raises(AgentPlanningError, match="not valid JSON"):
        parse_action("{not json")


def test_parse_non_object_response_raises() -> None:
    with pytest.raises(AgentPlanningError, match="JSON object"):
        parse_action([1, 2, 3])


def test_parse_unknown_action_type_raises() -> None:
    with pytest.raises(AgentPlanningError, match="type"):
        parse_action({"type": "delete_file", "tool_name": "x"})


def test_parse_tool_call_without_name_raises() -> None:
    with pytest.raises(AgentPlanningError, match="tool_name"):
        parse_action({"type": "tool_call", "arguments": {}})


def test_parse_tool_call_with_non_mapping_arguments_raises() -> None:
    with pytest.raises(AgentPlanningError, match="arguments"):
        parse_action({"type": "tool_call", "tool_name": "search_code", "arguments": [1]})


def test_parse_final_answer_without_content_raises() -> None:
    with pytest.raises(AgentPlanningError, match="content"):
        parse_action({"type": "final_answer"})


def test_parse_unknown_tool_with_allowlist_raises() -> None:
    with pytest.raises(AgentPlanningError, match="unknown tool"):
        parse_action(
            {"type": "tool_call", "tool_name": "drop_tables", "arguments": {}},
            available_tools={"search_code"},
        )


def test_parse_known_tool_with_allowlist_passes() -> None:
    action = parse_action(
        {"type": "tool_call", "tool_name": "search_code", "arguments": {}},
        available_tools={"search_code"},
    )

    assert action.tool_name == "search_code"


def test_parse_does_not_echo_argument_values_in_errors() -> None:
    with pytest.raises(AgentPlanningError) as exc_info:
        parse_action(
            {"type": "tool_call", "tool_name": "drop_tables", "arguments": {"password": "leak"}},
            available_tools={"search_code"},
        )

    assert "leak" not in exc_info.value.message
    assert "leak" not in str(exc_info.value.details)


# ---------------------------------------------------------------------------
# MockPlanner planning
# ---------------------------------------------------------------------------


def test_mock_planner_runs_script_then_final_answer() -> None:
    script = [
        AgentAction(
            type=AgentActionType.TOOL_CALL,
            tool_name="search_code",
            arguments={"query": "x"},
        ),
        AgentAction(
            type=AgentActionType.TOOL_CALL,
            tool_name="build_context",
            arguments={"task": "x"},
        ),
    ]
    planner = MockPlanner(script=script)

    first = planner.plan("task", _context(), _tool_schemas(("search_code", "build_context")))
    second = planner.plan("task", _context(), _tool_schemas(("search_code", "build_context")))
    third = planner.plan("task", _context(), _tool_schemas(("search_code", "build_context")))

    assert first.tool_name == "search_code"
    assert second.tool_name == "build_context"
    assert third.type is AgentActionType.FINAL_ANSWER


def test_mock_planner_without_repository_answers_immediately() -> None:
    planner = MockPlanner()

    action = planner.plan("task", _context(repository_id=None), _tool_schemas(("search_code",)))

    assert action.type is AgentActionType.FINAL_ANSWER
    assert action.content


def test_mock_planner_default_script_uses_available_tools() -> None:
    planner = MockPlanner()
    schemas = _tool_schemas(("repository_summary", "search_code"))
    context = _context()

    first = planner.plan("task", context, schemas)

    assert first.type is AgentActionType.TOOL_CALL
    assert first.tool_name == "repository_summary"
    assert first.arguments == {"repository_id": "repo-1"}


def test_mock_planner_final_answer_cites_evidence() -> None:
    from app.tools.result import ToolResult

    planner = MockPlanner(script=[])
    planner.observe(
        ToolResult(
            tool_name="search_code",
            success=True,
            data={
                "results": [
                    {
                        "file_path": "app/main.py",
                        "symbol_name": "create_app",
                        "start_line": 24,
                    }
                ]
            },
            execution_time_ms=1.0,
        )
    )

    answer = planner.plan("task", _context(), _tool_schemas(("search_code",)))

    assert answer.type is AgentActionType.FINAL_ANSWER
    assert "app/main.py:24 create_app" in answer.content
