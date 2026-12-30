"""Integration tests for the agent task API against a real repository."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


SOURCE = (
    '"""Order calculations."""\n'
    "\n"
    "def calculate_total(amount: float) -> float:\n"
    '    """Calculate the order total."""\n'
    "    return max(amount, 0.0)\n"
    "\n"
    "class OrderService:\n"
    "    def calculate(self, amount: float) -> float:\n"
    "        return calculate_total(amount)\n"
)


@pytest.fixture
def agent_repository(client: TestClient, make_repo: object) -> str:
    root = make_repo({"orders.py": SOURCE}, name="agent_api_repo")
    response = client.post("/api/v1/repositories/scan", json={"path": str(root)})
    assert response.status_code == 200, response.text
    return response.json()["repository"]["id"]


def test_submit_agent_task_returns_completed_result(
    client: TestClient,
    agent_repository: str,
) -> None:
    response = client.post(
        "/api/v1/agent/tasks",
        json={"task": "analyze order total calculation", "repository_id": agent_repository},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["task_id"]
    assert payload["status"] == "completed"
    assert payload["termination_reason"] == "final_answer"
    assert payload["tool_calls"] >= 1
    assert payload["iterations"] >= payload["tool_calls"]
    assert payload["final_answer"]
    assert "orders.py" in payload["final_answer"]
    assert len(payload["tool_call_summary"]) == payload["tool_calls"]
    assert all(item["success"] for item in payload["tool_call_summary"])


def test_get_agent_task_result_by_id(
    client: TestClient,
    agent_repository: str,
) -> None:
    submitted = client.post(
        "/api/v1/agent/tasks",
        json={"task": "find the calculate function", "repository_id": agent_repository},
    ).json()
    task_id = submitted["task_id"]

    response = client.get(f"/api/v1/agent/tasks/{task_id}")

    assert response.status_code == 200
    assert response.json()["task_id"] == task_id
    assert response.json()["status"] == "completed"


def test_get_agent_task_trace(
    client: TestClient,
    agent_repository: str,
) -> None:
    submitted = client.post(
        "/api/v1/agent/tasks",
        json={"task": "inspect repository structure", "repository_id": agent_repository},
    ).json()
    task_id = submitted["task_id"]

    response = client.get(f"/api/v1/agent/tasks/{task_id}/trace")

    assert response.status_code == 200
    trace = response.json()
    assert trace["task_id"] == task_id
    assert trace["status"] == "completed"
    assert len(trace["steps"]) == trace["iterations"]
    assert any(step["action"]["type"] == "final_answer" for step in trace["steps"])
    tool_steps = [step for step in trace["steps"] if step["tool_result"] is not None]
    assert len(tool_steps) == trace["tool_calls"]
    assert all(step["tool_result"]["success"] for step in tool_steps)


def test_agent_task_invalid_request_is_rejected(client: TestClient) -> None:
    response = client.post("/api/v1/agent/tasks", json={"repository_id": "repo-1"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_agent_task_blank_task_is_rejected(client: TestClient) -> None:
    response = client.post(
        "/api/v1/agent/tasks",
        json={"task": "   ", "repository_id": "repo-1"},
    )

    assert response.status_code == 422


def test_agent_task_unknown_task_returns_not_found(client: TestClient) -> None:
    response = client.get("/api/v1/agent/tasks/no-such-task")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "agent_task_not_found"


def test_agent_trace_unknown_task_returns_not_found(client: TestClient) -> None:
    response = client.get("/api/v1/agent/tasks/no-such-task/trace")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "agent_task_not_found"
