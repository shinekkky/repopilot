#!/usr/bin/env python3
"""Start a real HTTP process and exercise the P1 repository-intelligence API."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STARTUP_TIMEOUT_SECONDS = 20.0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _request(
    method: str,
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> tuple[int, dict[str, str], Any, str]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if request_id:
        headers["X-Request-ID"] = request_id
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=5.0) as response:
            raw = response.read().decode("utf-8")
            return response.status, dict(response.headers.items()), json.loads(raw), raw
    except HTTPError as exc:
        raw = exc.read().decode("utf-8")
        return exc.code, dict(exc.headers.items()), json.loads(raw), raw


def _wait_until_live(base_url: str) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            status_code, _headers, _body, _raw = _request("GET", f"{base_url}/api/v1/health/live")
        except URLError:
            time.sleep(0.1)
            continue
        if status_code == 200:
            return
        time.sleep(0.1)
    raise RuntimeError(f"API did not become live within {STARTUP_TIMEOUT_SECONDS:.0f}s")


def _create_fixture_repository(root: Path) -> None:
    package = root / "orders"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("from .service import calculate_total\n", encoding="utf-8")
    (package / "service.py").write_text(
        '"""Order service."""\n'
        "\n"
        "from .tax import calculate_tax\n"
        "\n"
        "def calculate_total(amount: float, rate: float) -> float:\n"
        '    """Calculate order total including tax."""\n'
        "    if amount < 0:\n"
        "        raise ValueError('amount must be positive')\n"
        "    return amount + calculate_tax(amount, rate)\n",
        encoding="utf-8",
    )
    (package / "tax.py").write_text(
        "def calculate_tax(amount: float, rate: float) -> float:\n    return amount * rate\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text("# Smoke repository\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=must-not-be-indexed\n", encoding="utf-8")


def main() -> int:
    """Run the P1 HTTP smoke test and return an exit code."""

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    succeeded = False

    with tempfile.TemporaryDirectory(prefix="repopilot-p1-smoke-") as temp_dir:
        temp_path = Path(temp_dir)
        repository_root = temp_path / "fixture_repo"
        _create_fixture_repository(repository_root)
        environment = os.environ.copy()
        environment.update(
            {
                "REPOPILOT_LOG_LEVEL": "WARNING",
                "REPOPILOT_LOG_FORMAT": "text",
                "REPOPILOT_DATABASE_URL": f"sqlite:///{(temp_path / 'smoke.db').as_posix()}",
                "REPOPILOT_WORKSPACE_ROOT": str(temp_path / "workspaces"),
            }
        )
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--no-access-log",
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

        try:
            _wait_until_live(base_url)

            scan_status, _headers, scan, _raw = _request(
                "POST",
                f"{base_url}/api/v1/repositories/scan",
                payload={"path": str(repository_root)},
                request_id="p1-smoke-request",
            )
            assert scan_status == 200, scan
            repository_id = scan["repository"]["id"]

            get_status, _headers, repository, _raw = _request(
                "GET", f"{base_url}/api/v1/repositories/{repository_id}"
            )
            assert get_status == 200
            assert "root_path" not in repository

            files_status, _headers, files, files_raw = _request(
                "GET", f"{base_url}/api/v1/repositories/{repository_id}/files"
            )
            assert files_status == 200
            relative_paths = {item["relative_path"] for item in files["files"]}
            assert ".env" not in relative_paths
            assert str(repository_root) not in files_raw

            symbols_status, _headers, symbols, _raw = _request(
                "GET",
                f"{base_url}/api/v1/repositories/{repository_id}/symbols",
                request_id="p1-symbols-request",
            )
            assert symbols_status == 200
            assert symbols["total"] >= 5

            deps_status, _headers, dependencies, _raw = _request(
                "GET",
                f"{base_url}/api/v1/repositories/{repository_id}/dependencies",
                request_id="p1-deps-request",
            )
            assert deps_status == 200
            assert dependencies["nodes"]
            assert any(edge["dependency_kind"] == "internal" for edge in dependencies["edges"])

            search_status, _headers, search, _raw = _request(
                "POST",
                f"{base_url}/api/v1/repositories/{repository_id}/search",
                payload={"query": "calculate total amount", "limit": 5},
            )
            assert search_status == 200
            assert search["results"]
            assert search["semantic_status"]["available"] is False

            context_status, _headers, context, context_raw = _request(
                "POST",
                f"{base_url}/api/v1/repositories/{repository_id}/context",
                payload={
                    "task": "fix order total boundary bug",
                    "token_budget": 1024,
                    "limit": 5,
                },
            )
            assert context_status == 200
            assert context["code_snippets"]
            assert context["estimated_token_usage"] <= 1024
            assert str(repository_root) not in context_raw

            print(
                f"scan: {scan_status} files={scan['files_scanned']} "
                f"symbols={scan['symbols_indexed']}"
            )
            print(f"files: {files_status} visible={len(files['files'])}")
            print(f"symbols: {symbols_status} total={symbols['total']}")
            print(f"dependencies: {deps_status} nodes={len(dependencies['nodes'])}")
            print(f"search: {search_status} results={search['total']}")
            print(
                "context: "
                f"{context_status} snippets={len(context['code_snippets'])} "
                f"tokens={context['estimated_token_usage']}"
            )
            print("Repository API smoke test passed.")
            succeeded = True
            return 0
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            output = process.stdout.read() if process.stdout else ""
            if not succeeded:
                print("Server output:", file=sys.stderr)
                print(output, file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
