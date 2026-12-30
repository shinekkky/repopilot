"""Full workspace + patch workflow through the HTTP API against a real filesystem."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from app.core.config import Settings
from app.main import create_app
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration

SOURCE = "def total(amount: int) -> int:\n    return max(amount, 0)\n"


def _norm(text: str) -> str:
    """Normalize CRLF to LF so comparisons are newline-translation agnostic."""

    return text.replace("\r\n", "\n")


@pytest.fixture
def app(test_settings: Settings) -> FastAPI:
    return create_app(test_settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def scanned(client: TestClient, make_repo: object) -> tuple[str, Path]:
    root = make_repo({"orders.py": SOURCE, "README.md": "# Orders\n"}, name="api_repo")
    response = client.post("/api/v1/repositories/scan", json={"path": str(root)})
    assert response.status_code == 200, response.text
    return response.json()["repository"]["id"], root


def test_full_workspace_patch_flow(client: TestClient, scanned: tuple[str, Path]) -> None:
    repository_id, root = scanned

    # Create an isolated workspace snapshot.
    ws = client.post("/api/v1/workspaces", json={"repository_id": repository_id})
    assert ws.status_code == 200, ws.text
    workspace_id = ws.json()["workspace_id"]

    files = client.get(f"/api/v1/workspaces/{workspace_id}/files")
    assert files.status_code == 200
    assert {item["relative_path"] for item in files.json()["files"]} == {"orders.py", "README.md"}

    content = client.get(
        f"/api/v1/workspaces/{workspace_id}/files/content",
        params={"path": "orders.py"},
    )
    assert content.status_code == 200
    assert _norm(content.json()["content"]) == SOURCE

    # Create a patch proposal.
    created = client.post(
        "/api/v1/patches",
        json={
            "workspace_id": workspace_id,
            "description": "clamp to 10",
            "changes": [
                {
                    "operation": "modify",
                    "path": "orders.py",
                    "content": "def total(a):\n    return max(a, 10)\n",
                }
            ],
        },
    )
    assert created.status_code == 200, created.text
    patch_id = created.json()["patch_id"]
    assert created.json()["status"] == "pending_approval"
    assert "--- a/orders.py" in created.json()["diff"]

    # Applying before approval is refused.
    unapproved = client.post(f"/api/v1/patches/{patch_id}/apply")
    assert unapproved.status_code == 409
    assert unapproved.json()["error"]["code"] == "patch_approval_required"

    # Validate, approve, apply.
    assert client.post(f"/api/v1/patches/{patch_id}/validate").json()["valid"] is True
    assert client.post(f"/api/v1/patches/{patch_id}/approve").json()["status"] == "approved"
    applied = client.post(f"/api/v1/patches/{patch_id}/apply")
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "applied"

    changed = client.get(
        f"/api/v1/workspaces/{workspace_id}/files/content",
        params={"path": "orders.py"},
    )
    assert "return max(a, 10)" in changed.json()["content"]
    # The original repository is untouched.
    assert (root / "orders.py").read_text(encoding="utf-8") == SOURCE

    # Rollback restores the previous content.
    rolled_back = client.post(f"/api/v1/patches/{patch_id}/rollback")
    assert rolled_back.status_code == 200
    assert rolled_back.json()["status"] == "rolled_back"

    restored = client.get(
        f"/api/v1/workspaces/{workspace_id}/files/content",
        params={"path": "orders.py"},
    )
    assert _norm(restored.json()["content"]) == SOURCE


def test_path_traversal_rejected_over_http(client: TestClient, scanned: tuple[str, Path]) -> None:
    repository_id, _root = scanned
    workspace_id = client.post("/api/v1/workspaces", json={"repository_id": repository_id}).json()[
        "workspace_id"
    ]

    response = client.get(
        f"/api/v1/workspaces/{workspace_id}/files/content",
        params={"path": "../orders.py"},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "workspace_path_error"
