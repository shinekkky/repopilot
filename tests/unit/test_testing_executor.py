"""Unit tests for the secure sandbox executor (command construction and gating).

These tests verify the sandbox adapter's isolation flags and policy. They do
not claim to verify real container execution; that requires a running runtime.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from app.core.config import Settings
from app.core.exceptions import SandboxUnavailableError, TestExecutionDisabledError
from app.testing.executor import (
    SandboxExecutor,
    SandboxPolicy,
    _run_process,
    build_docker_argv,
    build_entrypoint,
)
from app.testing.models import CommandProfile, TestFramework
from pydantic import ValidationError


def _settings(tmp_path: Path, *, enabled: bool = True) -> Settings:
    return Settings(
        _env_file=None,
        environment="testing",
        database_url=f"sqlite:///{(tmp_path / 't.db').as_posix()}",
        workspace_root=tmp_path / "ws",
        testing_execution_enabled=enabled,
    )


def test_build_entrypoint_for_pytest_and_unittest() -> None:
    assert build_entrypoint(TestFramework.PYTEST, "all", None) == (
        "python",
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        "-q",
    )
    assert (
        build_entrypoint(TestFramework.PYTEST, "file", "tests/test_x.py")[-1] == "tests/test_x.py"
    )
    assert build_entrypoint(TestFramework.UNITTEST, "discover", None)[:3] == (
        "python",
        "-m",
        "unittest",
    )
    assert build_entrypoint(TestFramework.UNITTEST, "module", "tests.test_x") == (
        "python",
        "-m",
        "unittest",
        "tests.test_x",
    )


def test_docker_argv_includes_isolation_flags(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    profile = CommandProfile(
        framework=TestFramework.PYTEST,
        mode="all",
        target=None,
        entrypoint=build_entrypoint(TestFramework.PYTEST, "all", None),
    )

    argv = build_docker_argv(
        profile, tmp_path / "ws", settings, container_name="repopilot-test-abc123"
    )

    assert argv[0] == "docker"
    assert "--network=none" in argv
    assert "--read-only" in argv
    assert "--cap-drop" in argv and "ALL" in argv
    assert "--security-opt" in argv and "no-new-privileges" in argv
    assert "--user" in argv and "1000:1000" in argv
    assert "--name" in argv and "repopilot-test-abc123" in argv
    assert "-v" in argv and any(":ro" in arg for arg in argv if ":/workspace" in arg)
    assert any("--tmpfs" in arg or arg.startswith("/tmp:") for arg in argv)
    assert settings.testing_image in argv
    assert "/var/run/docker.sock" not in argv


def test_testing_image_rejects_shell_metacharacters(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url=f"sqlite:///{(tmp_path / 't.db').as_posix()}",
            workspace_root=tmp_path / "ws",
            testing_image="python:3.11; rm -rf /",
        )


def test_sandbox_policy_requires_enabled_flag(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enabled=False)

    with pytest.raises(TestExecutionDisabledError):
        SandboxPolicy(settings).authorize()


def test_sandbox_policy_requires_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path, enabled=True)
    monkeypatch.setattr("app.testing.executor.detect_runtime", lambda: False)

    with pytest.raises(SandboxUnavailableError):
        SandboxPolicy(settings).authorize()


def test_executor_refuses_when_disabled(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enabled=False)
    profile = CommandProfile(framework=TestFramework.PYTEST, mode="all", entrypoint=())

    with pytest.raises(TestExecutionDisabledError):
        SandboxExecutor(settings).run(profile, tmp_path / "ws")


def test_run_process_captures_output_and_exit_code() -> None:
    result = _run_process(
        [sys.executable, "-c", "print('hello')"],
        timeout_seconds=30,
        max_output_bytes=1_000_000,
    )

    assert result.exit_code == 0
    assert "hello" in result.stdout
    assert result.timed_out is False


def test_run_process_truncates_output() -> None:
    result = _run_process(
        [sys.executable, "-c", "print('x' * 10000)"],
        timeout_seconds=30,
        max_output_bytes=100,
    )

    assert result.stdout_truncated is True
    assert len(result.stdout) <= 100


def test_run_process_terminates_on_timeout() -> None:
    result = _run_process(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout_seconds=1,
        max_output_bytes=1000,
    )

    assert result.timed_out is True
    assert result.exit_code is None
