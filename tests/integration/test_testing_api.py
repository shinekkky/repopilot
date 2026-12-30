"""Testing API integration tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from app.core.config import Settings
from app.main import create_app
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


@pytest.fixture
def app(test_settings: Settings) -> FastAPI:
    return create_app(test_settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace(client: TestClient, make_repo: object) -> str:
    root = make_repo(
        {"tests/test_x.py": "def test_x():\n    assert True\n"}, name="api_testing_repo"
    )
    scan = client.post("/api/v1/repositories/scan", json={"path": str(root)})
    repository_id = scan.json()["repository"]["id"]
    ws = client.post("/api/v1/workspaces", json={"repository_id": repository_id})
    return ws.json()["workspace_id"]


def test_discover_endpoint(client: TestClient, workspace: str) -> None:
    response = client.post("/api/v1/testing/discover", json={"workspace_id": workspace})

    assert response.status_code == 200
    assert response.json()["framework"] == "pytest"
    assert "tests/test_x.py" in response.json()["test_files"]


def test_run_without_sandbox_returns_unavailable(client: TestClient, workspace: str) -> None:
    response = client.post(
        "/api/v1/testing/runs",
        json={"workspace_id": workspace, "framework": "pytest"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "sandbox_unavailable"
    assert payload["error"]


def test_run_metadata_and_logs_endpoints(client: TestClient, workspace: str) -> None:
    created = client.post(
        "/api/v1/testing/runs",
        json={"workspace_id": workspace, "framework": "pytest"},
    )
    run_id = created.json()["run_id"]

    got = client.get(f"/api/v1/testing/runs/{run_id}")
    assert got.status_code == 200
    assert got.json()["run_id"] == run_id

    logs = client.get(f"/api/v1/testing/runs/{run_id}/logs")
    assert logs.status_code == 200

    analysis = client.get(f"/api/v1/testing/runs/{run_id}/analysis")
    assert analysis.status_code == 200

    listed = client.get("/api/v1/testing/runs")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1


def test_list_runs_pagination(client: TestClient, workspace: str) -> None:
    for _ in range(2):
        client.post("/api/v1/testing/runs", json={"workspace_id": workspace, "framework": "pytest"})

    listed = client.get("/api/v1/testing/runs", params={"workspace_id": workspace, "limit": 1})
    assert listed.status_code == 200
    assert listed.json()["total"] == 2
    assert len(listed.json()["runs"]) == 1
