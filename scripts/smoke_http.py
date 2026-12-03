#!/usr/bin/env python3
"""Start a real local API process and verify health endpoints over HTTP."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STARTUP_TIMEOUT_SECONDS = 20.0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _get(url: str) -> tuple[int, dict[str, str], str]:
    request = Request(url, headers={"X-Request-ID": "p0-smoke-test"})
    try:
        with urlopen(request, timeout=2.0) as response:
            body = response.read().decode("utf-8")
            return response.status, dict(response.headers.items()), body
    except HTTPError as exc:
        body = exc.read().decode("utf-8")
        return exc.code, dict(exc.headers.items()), body


def _wait_until_live(base_url: str) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            status_code, _headers, _body = _get(f"{base_url}/api/v1/health/live")
        except URLError:
            time.sleep(0.1)
            continue
        if status_code == 200:
            return
        time.sleep(0.1)
    raise RuntimeError(f"API did not become live within {STARTUP_TIMEOUT_SECONDS:.0f}s")


def main() -> int:
    """Run the smoke test and return a process exit code."""

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"

    with tempfile.TemporaryDirectory(prefix="repopilot-p0-smoke-") as temp_dir:
        database_path = Path(temp_dir) / "smoke.db"
        environment = os.environ.copy()
        environment.update(
            {
                "REPOPILOT_LOG_LEVEL": "WARNING",
                "REPOPILOT_LOG_FORMAT": "text",
                "REPOPILOT_DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
                "REPOPILOT_WORKSPACE_ROOT": str(Path(temp_dir) / "workspaces"),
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

            live_status, live_headers, live_body = _get(f"{base_url}/api/v1/health/live")
            ready_status, _ready_headers, ready_body = _get(f"{base_url}/api/v1/health/ready")
            missing_status, _missing_headers, missing_body = _get(f"{base_url}/api/v1/missing")

            live = json.loads(live_body)
            ready = json.loads(ready_body)
            missing = json.loads(missing_body)

            assert live_status == 200, live_status
            assert live["status"] == "ok"
            assert ready_status == 200, ready_status
            assert ready["checks"] == {"database": "ok"}
            assert missing_status == 404, missing_status
            assert missing["error"]["code"] == "http_404"
            request_id = next(
                (value for key, value in live_headers.items() if key.lower() == "x-request-id"),
                None,
            )
            assert request_id == "p0-smoke-test"

            print(f"liveness: {live_status} status={live['status']}")
            print(f"readiness: {ready_status} checks={ready['checks']}")
            print(f"error-envelope: {missing_status} code={missing['error']['code']}")
            print("HTTP smoke test passed.")
            return 0
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            output = process.stdout.read() if process.stdout else ""
            if process.returncode not in {0, 1}:
                print("Server output:", file=sys.stderr)
                print(output, file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
