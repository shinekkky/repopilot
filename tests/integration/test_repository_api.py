"""Repository intelligence HTTP API integration tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def _scan(client: TestClient, root: Path) -> dict[str, object]:
    response = client.post("/api/v1/repositories/scan", json={"path": str(root)})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def scanned_repository(
    client: TestClient,
    make_repo: object,
) -> dict[str, object]:
    root = make_repo(
        {
            "pkg/__init__.py": "from .service import calculate_total\n",
            "pkg/service.py": (
                '"""Order service."""\n'
                "\n"
                "def calculate_total(amount: float) -> float:\n"
                '    """Calculate order total."""\n'
                "    return max(amount, 0.0)\n"
            ),
            "web/app.js": "export function calculateTotal(amount) { return amount; }\n",
            "README.md": "# Demo\n",
            ".env": "SECRET=value\n",
        },
        name="api_repo",
    )
    return _scan(client, root)


def test_scan_returns_public_metadata_without_root_path(
    scanned_repository: dict[str, object],
) -> None:
    repository = scanned_repository["repository"]
    assert isinstance(repository, dict)
    assert repository["display_name"] == "api_repo"
    assert repository["file_count"] == 4
    assert repository["symbol_count"] >= 3
    assert "root_path" not in repository
    assert scanned_repository["fts_available"] is True
    assert scanned_repository["parse_errors"] == 0


def test_scan_is_incremental_and_reuses_repository_id(
    client: TestClient,
    make_repo: object,
) -> None:
    root = make_repo({"app.py": "def run() -> None:\n    pass\n"}, name="rescan_repo")

    first = _scan(client, root)
    second = _scan(client, root)

    assert first["repository"]["id"] == second["repository"]["id"]
    assert second["index_version"] == 2
    assert second["changed_files"] == 0
    assert second["unchanged_files"] == 1


def test_get_repository(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    response = client.get(f"/api/v1/repositories/{repository_id}")

    assert response.status_code == 200
    assert response.json()["id"] == repository_id


def test_list_files_has_no_content_or_absolute_paths(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    response = client.get(f"/api/v1/repositories/{repository_id}/files")

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 4
    assert {file["relative_path"] for file in payload["files"]} == {
        "pkg/__init__.py",
        "pkg/service.py",
        "web/app.js",
        "README.md",
    }
    assert all("content" not in file for file in payload["files"])
    assert all("absolute_path" not in file for file in payload["files"])


def test_list_files_filters_language(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    response = client.get(
        f"/api/v1/repositories/{repository_id}/files",
        params={"language": "javascript"},
    )

    assert response.status_code == 200
    assert [file["relative_path"] for file in response.json()["files"]] == ["web/app.js"]


def test_list_symbols_filters_by_name_and_type(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    response = client.get(
        f"/api/v1/repositories/{repository_id}/symbols",
        params={"name": "calculate_total", "symbol_type": "function"},
    )

    assert response.status_code == 200
    symbols = response.json()["symbols"]
    assert len(symbols) == 1
    assert symbols[0]["qualified_name"] == "pkg.service.calculate_total"
    assert symbols[0]["start_line"] == 3


def test_dependency_endpoint_returns_static_graph(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    response = client.get(
        f"/api/v1/repositories/{repository_id}/dependencies",
        params={"module": "pkg.service", "depth": 1},
    )

    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload["nodes"], list)
    assert isinstance(payload["edges"], list)
    assert any(node["id"] == "pkg.service" for node in payload["nodes"])


def test_search_endpoint_returns_reasons_and_degradation(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    response = client.post(
        f"/api/v1/repositories/{repository_id}/search",
        json={"query": "calculate total amount", "limit": 5},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["results"]
    assert payload["results"][0]["match_reason"]
    assert payload["retrieval_mode"] == "keyword_only"
    assert payload["semantic_status"]["available"] is False


def test_context_endpoint_returns_bounded_context(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    response = client.post(
        f"/api/v1/repositories/{repository_id}/context",
        json={
            "task": "fix calculate_total boundary bug",
            "token_budget": 1024,
            "limit": 5,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["repository_summary"]["repository_id"] == repository_id
    assert payload["code_snippets"]
    assert payload["estimated_token_usage"] <= 1024
    assert payload["semantic_status"]["available"] is False


def test_repository_not_found_uses_error_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/repositories/missing")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "repository_not_found"
    assert error["category"] == "repository"


def test_scan_missing_path_returns_400(client: TestClient, tmp_path: Path) -> None:
    response = client.post(
        "/api/v1/repositories/scan",
        json={"path": str(tmp_path / "missing")},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "repository_path_error"


def test_scan_blank_path_returns_validation_error(client: TestClient) -> None:
    response = client.post("/api/v1/repositories/scan", json={"path": "   "})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_search_limit_over_configuration_is_rejected(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    response = client.post(
        f"/api/v1/repositories/{repository_id}/search",
        json={"query": "calculate", "limit": 60},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_input"


def test_request_id_is_preserved_across_repository_requests(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    response = client.get(
        f"/api/v1/repositories/{repository_id}",
        headers={"X-Request-ID": "repository-test-request"},
    )

    assert response.headers["X-Request-ID"] == "repository-test-request"
    assert response.json()["display_name"] == "api_repo"


def test_sensitive_file_is_not_listed(
    client: TestClient,
    scanned_repository: dict[str, object],
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    payload = client.get(f"/api/v1/repositories/{repository_id}/files").json()

    assert ".env" not in {file["relative_path"] for file in payload["files"]}


def test_openapi_documents_repository_routes(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert "/api/v1/repositories/scan" in paths
    assert "/api/v1/repositories/{repository_id}/files" in paths
    assert "/api/v1/repositories/{repository_id}/symbols" in paths
    assert "/api/v1/repositories/{repository_id}/dependencies" in paths
    assert "/api/v1/repositories/{repository_id}/search" in paths
    assert "/api/v1/repositories/{repository_id}/context" in paths


def test_api_responses_do_not_expose_temp_repository_root(
    client: TestClient,
    scanned_repository: dict[str, object],
    tmp_path: Path,
) -> None:
    repository_id = scanned_repository["repository"]["id"]  # type: ignore[index]

    serialized = json.dumps(scanned_repository)
    serialized += client.get(f"/api/v1/repositories/{repository_id}").text
    serialized += client.get(f"/api/v1/repositories/{repository_id}/files").text

    assert str(tmp_path) not in serialized
