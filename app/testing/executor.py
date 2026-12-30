"""Secure test execution.

Test execution runs only inside a container runtime (Docker). A subprocess
timeout plus a command allowlist is **not** treated as a sandbox: if no real
container runtime is available, execution returns ``SANDBOX_UNAVAILABLE`` and
never falls back to running tests on the host.

The executor builds the container command itself from a server-validated
``CommandProfile``. It never accepts a shell string, never uses ``shell=True``,
and never allows the repository to influence container startup flags.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from app.core.config import Settings
from app.core.exceptions import SandboxUnavailableError, TestExecutionDisabledError
from app.testing.models import CommandProfile, TestFramework

#: Fixed non-root UID/GID used inside the container.
SANDBOX_UID = "1000:1000"
#: Fixed CPU limit for the container (a fractional number of CPUs).
SANDBOX_CPUS = "1.0"
#: Size of the writable, noexec tmpfs mounted at ``/tmp``.
TMPFS_SIZE = "64m"
#: Read chunk size used while capping captured output.
_READ_CHUNK = 8192


@dataclass(frozen=True)
class TestExecutionResult:
    """Raw result of one containerized test execution."""

    exit_code: int | None
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    timed_out: bool
    sandbox_metadata: dict[str, Any] = field(default_factory=dict)


class TestRunner(Protocol):
    """Contract every test runner implements."""

    def run(self, profile: CommandProfile, workspace_dir: Path) -> TestExecutionResult: ...


def detect_runtime() -> bool:
    """Return whether a usable container runtime is available."""

    try:
        result = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return result.returncode == 0
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return False


class SandboxPolicy:
    """Gate test execution on an enabled policy and a live runtime."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def authorize(self) -> None:
        """Raise unless execution is enabled and a runtime is available."""

        if not self._settings.testing_execution_enabled:
            raise TestExecutionDisabledError(
                "Test execution is disabled. Enable REPOPILOT_TESTING_EXECUTION_ENABLED "
                "and provide a container runtime before running tests."
            )
        if not detect_runtime():
            raise SandboxUnavailableError(
                "No safe container runtime is available; refusing host execution. "
                "Start Docker and configure a trusted test image."
            )


def build_entrypoint(
    framework: TestFramework,
    mode: str,
    target: str | None,
) -> tuple[str, ...]:
    """Build the fixed, allowlisted in-container entrypoint (never a shell)."""

    if framework is TestFramework.PYTEST:
        base = ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
        if mode == "all" or target is None:
            return tuple(base)
        return (*base, target)

    # unittest
    if mode == "module" and target:
        return ("python", "-m", "unittest", target)
    start_dir = target or "."
    return ("python", "-m", "unittest", "discover", "-s", start_dir, "-p", "test*.py", "-q")


def build_docker_argv(
    profile: CommandProfile,
    workspace_dir: Path,
    settings: Settings,
    *,
    container_name: str,
) -> list[str]:
    """Construct the Docker command with every isolation flag, in argv form."""

    return [
        "docker",
        "run",
        "--rm",
        "--name",
        container_name,
        "--network=none",
        "--user",
        SANDBOX_UID,
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--memory",
        f"{settings.sandbox_max_memory_mb}m",
        "--cpus",
        SANDBOX_CPUS,
        "--pids-limit",
        str(settings.sandbox_max_pids),
        "--tmpfs",
        f"/tmp:rw,noexec,nosuid,size={TMPFS_SIZE}",
        "-v",
        f"{workspace_dir}:/workspace:ro",
        "-w",
        "/workspace",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "PYTHONUNBUFFERED=1",
        "-e",
        "TMPDIR=/tmp",
        settings.testing_image,
        *profile.entrypoint,
    ]


def _sandbox_metadata(settings: Settings) -> dict[str, Any]:
    return {
        "runtime": "docker",
        "image": settings.testing_image,
        "network": "none",
        "read_only_root": True,
        "non_root": True,
        "uid_gid": SANDBOX_UID,
        "cap_drop": "ALL",
        "no_new_privileges": True,
        "memory_mb": settings.sandbox_max_memory_mb,
        "cpus": SANDBOX_CPUS,
        "pids_limit": settings.sandbox_max_pids,
        "workspace_mount": "ro",
        "tmpfs": "noexec,nosuid",
    }


class SandboxExecutor:
    """Execute a test profile inside a locked-down Docker container."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._policy = SandboxPolicy(settings)

    def run(self, profile: CommandProfile, workspace_dir: Path) -> TestExecutionResult:
        """Run ``profile`` in a container; raise if no runtime is available."""

        self._policy.authorize()
        container_name = f"repopilot-test-{uuid4().hex[:12]}"
        argv = build_docker_argv(
            profile,
            workspace_dir,
            self._settings,
            container_name=container_name,
        )
        result = _run_process(
            argv,
            timeout_seconds=float(self._settings.testing_max_duration_seconds),
            max_output_bytes=self._settings.testing_max_output_bytes,
        )
        if result.timed_out:
            # Killing the docker client does not reliably stop the container, so
            # terminate it explicitly by name and force-remove it.
            _kill_container(container_name)
        return TestExecutionResult(
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
            stdout_truncated=result.stdout_truncated,
            stderr_truncated=result.stderr_truncated,
            timed_out=result.timed_out,
            sandbox_metadata=_sandbox_metadata(self._settings),
        )


def _run_process(
    argv: list[str],
    *,
    timeout_seconds: float,
    max_output_bytes: int,
) -> TestExecutionResult:
    """Run ``argv`` without a shell, capping output and enforcing a timeout."""

    process = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=(os.name != "nt"),
    )

    stdout_parts: list[bytes] = []
    stderr_parts: list[bytes] = []
    stdout_truncated = [False]
    stderr_truncated = [False]

    threads = [
        threading.Thread(
            target=_drain,
            args=(process.stdout, stdout_parts, stdout_truncated, max_output_bytes),
            daemon=True,
        ),
        threading.Thread(
            target=_drain,
            args=(process.stderr, stderr_parts, stderr_truncated, max_output_bytes),
            daemon=True,
        ),
    ]
    for thread in threads:
        thread.start()

    timed_out = False
    try:
        exit_code = process.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate(process)
        exit_code = None

    for thread in threads:
        thread.join(timeout=5)

    return TestExecutionResult(
        exit_code=exit_code,
        stdout=_decode(stdout_parts),
        stderr=_decode(stderr_parts),
        stdout_truncated=stdout_truncated[0],
        stderr_truncated=stderr_truncated[0],
        timed_out=timed_out,
    )


def _drain(
    stream: Any,
    parts: list[bytes],
    truncated_flag: list[bool],
    max_bytes: int,
) -> None:
    total = 0
    while True:
        chunk = stream.read(_READ_CHUNK)
        if not chunk:
            break
        if total < max_bytes:
            remaining = max_bytes - total
            parts.append(chunk[:remaining])
            total += min(len(chunk), remaining)
        if total >= max_bytes:
            truncated_flag[0] = True
        # Beyond the cap we keep draining (discarding) so the child never blocks.


def _kill_container(name: str) -> None:
    """Stop and force-remove a named container, best-effort."""

    for args in (["docker", "kill", name], ["docker", "rm", "-f", name]):
        with contextlib.suppress(Exception):
            subprocess.run(args, capture_output=True, timeout=10, check=False)


def _terminate(process: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                timeout=10,
                check=False,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except Exception:
        with contextlib.suppress(Exception):
            process.kill()


def _decode(parts: list[bytes]) -> str:
    return b"".join(parts).decode("utf-8", errors="replace")
