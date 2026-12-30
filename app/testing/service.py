"""Test discovery, execution, persistence, and analysis use cases."""

from __future__ import annotations

import re
import time
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import DatabaseManager
from app.core.exceptions import (
    InvalidInputError,
    SandboxUnavailableError,
    TestExecutionDisabledError,
    TestRunNotFoundError,
    TestRunStateError,
)
from app.patch.models import PatchFileChange
from app.testing.analyzer import analyze_test_run
from app.testing.discovery import discover_tests
from app.testing.executor import SandboxExecutor, TestRunner, build_entrypoint
from app.testing.models import (
    CommandProfile,
    DiscoveryReport,
    ParsedTestResult,
    TestAnalysisReport,
    TestCaseResult,
    TestFramework,
    TestRun,
    TestRunLogs,
    TestRunRecord,
    TestRunStatus,
    utc_now,
)
from app.testing.parser import parse_test_output
from app.workspace.service import WorkspaceService

_NODE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_./:\[\]()\-]+$")
_MODULE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_SHELL_METACHARS = frozenset(";&|`$<>\\\"' \t\n")


class TestingService:
    """Test discovery and execution, independent of HTTP and CLI presentation."""

    def __init__(
        self,
        session: Session,
        database: DatabaseManager,
        settings: Settings,
        *,
        runner: TestRunner | None = None,
        clock: object = time.perf_counter,
    ) -> None:
        self.session = session
        self.database = database
        self.settings = settings
        self._runner = runner if runner is not None else SandboxExecutor(settings)
        self._clock = clock
        self._workspace = WorkspaceService(session, database, settings)

    # ------------------------------------------------------------------
    # Discovery
    # ------------------------------------------------------------------

    def discover(self, workspace_id: str) -> DiscoveryReport:
        """Discover tests in a workspace without executing anything."""

        workspace_dir = self._workspace.get_directory(workspace_id)
        return discover_tests(workspace_dir)

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def run(
        self,
        workspace_id: str,
        framework: TestFramework,
        *,
        mode: str = "all",
        target: str | None = None,
        patch_id: str | None = None,
        task_id: str | None = None,
    ) -> TestRunRecord:
        """Run tests in the workspace inside a secure sandbox and persist the run."""

        workspace_dir = self._workspace.get_directory(workspace_id)
        self._validate_target(framework, mode, target, workspace_dir)
        entrypoint = build_entrypoint(framework, mode, target)
        profile = CommandProfile(
            framework=framework, mode=mode, target=target, entrypoint=entrypoint
        )

        self._enforce_concurrency()
        run_id = uuid4().hex
        run = TestRun(
            id=run_id,
            task_id=task_id,
            workspace_id=workspace_id,
            patch_id=patch_id,
            framework=framework.value,
            command_profile=profile.model_dump(mode="json"),
            status=TestRunStatus.PENDING,
        )
        self.session.add(run)
        self.session.flush()

        run.status = TestRunStatus.RUNNING
        run.started_at = utc_now()
        self.session.flush()

        started = self._clock()
        try:
            result = self._runner.run(profile, workspace_dir)
        except SandboxUnavailableError as exc:
            return self._finish(run, TestRunStatus.SANDBOX_UNAVAILABLE, started, error=exc.message)
        except TestExecutionDisabledError as exc:
            return self._finish(run, TestRunStatus.SANDBOX_UNAVAILABLE, started, error=exc.message)
        except Exception as exc:  # unexpected execution failure is recorded honestly
            return self._finish(run, TestRunStatus.ERROR, started, error=type(exc).__name__)

        return self._record_execution(run, profile, result, started)

    def _record_execution(
        self,
        run: TestRun,
        profile: CommandProfile,
        result: object,
        started: float,
    ) -> TestRunRecord:
        exit_code = getattr(result, "exit_code", None)
        timed_out = getattr(result, "timed_out", False)
        stdout = getattr(result, "stdout", "")
        stderr = getattr(result, "stderr", "")
        stdout_truncated = getattr(result, "stdout_truncated", False)
        stderr_truncated = getattr(result, "stderr_truncated", False)
        sandbox_metadata = getattr(result, "sandbox_metadata", {})

        if timed_out:
            status = TestRunStatus.TIMEOUT
        elif exit_code is None:
            status = TestRunStatus.ERROR
        elif exit_code == 0:
            status = TestRunStatus.PASSED
        else:
            status = TestRunStatus.FAILED

        framework = TestFramework(run.framework)
        parsed = parse_test_output(
            framework,
            exit_code,
            stdout,
            stderr,
            max_output_chars=self.settings.testing_max_output_bytes,
        )
        for case in parsed.failed_test_cases:
            self.session.add(
                TestCaseResult(
                    run_id=run.id,
                    test_id=str(case.get("test_id", "")),
                    status="error"
                    if status in (TestRunStatus.ERROR, TestRunStatus.TIMEOUT)
                    else "failed",
                    error_type=case.get("error_type"),
                    error_message=case.get("error_message"),
                    traceback_summary=case.get("traceback_summary"),
                    source_file=case.get("source_file"),
                    source_line=case.get("source_line"),
                )
            )

        run.status = status
        run.exit_code = exit_code
        run.completed_at = utc_now()
        run.duration_ms = max(0.0, (self._clock() - started) * 1000.0)
        run.stdout = stdout
        run.stderr = stderr
        run.stdout_truncated = stdout_truncated
        run.stderr_truncated = stderr_truncated
        run.sandbox_metadata = sandbox_metadata
        run.failure_summary = _failure_summary(status, parsed)
        self.session.flush()
        return _run_record(run, profile)

    def _finish(
        self,
        run: TestRun,
        status: TestRunStatus,
        started: float,
        *,
        error: str | None = None,
    ) -> TestRunRecord:
        run.status = status
        run.completed_at = utc_now()
        run.duration_ms = max(0.0, (self._clock() - started) * 1000.0)
        run.error = error
        self.session.flush()
        return _run_record(run, _profile_from_run(run))

    def _enforce_concurrency(self) -> None:
        active = self.session.scalar(
            select(func.count(TestRun.id)).where(
                TestRun.status.in_(
                    [
                        TestRunStatus.PENDING.value,
                        TestRunStatus.QUEUED.value,
                        TestRunStatus.RUNNING.value,
                    ]
                )
            )
        )
        if int(active or 0) >= self.settings.testing_max_concurrent_runs:
            raise TestRunStateError(
                "Test execution concurrency limit reached",
                details={"max_concurrent_runs": self.settings.testing_max_concurrent_runs},
            )

    # ------------------------------------------------------------------
    # Retrieval, cancellation, analysis
    # ------------------------------------------------------------------

    def get(self, run_id: str) -> TestRunRecord:
        """Return test-run metadata or raise a domain 404."""

        run = self._get_row(run_id)
        return _run_record(run, _profile_from_run(run))

    def get_logs(self, run_id: str) -> TestRunLogs:
        """Return the captured stdout/stderr for a run."""

        run = self._get_row(run_id)
        return TestRunLogs(
            run_id=run.id,
            stdout=run.stdout or "",
            stderr=run.stderr or "",
            stdout_truncated=run.stdout_truncated,
            stderr_truncated=run.stderr_truncated,
        )

    def list(
        self,
        *,
        workspace_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TestRunRecord], int]:
        """List persisted test runs with deterministic ordering."""

        conditions = []
        if workspace_id:
            conditions.append(TestRun.workspace_id == workspace_id)
        total = self.session.scalar(select(func.count(TestRun.id)).where(*conditions))
        runs = list(
            self.session.scalars(
                select(TestRun)
                .where(*conditions)
                .order_by(TestRun.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
        )
        return [_run_record(run, _profile_from_run(run)) for run in runs], int(total or 0)

    def cancel(self, run_id: str) -> TestRunRecord:
        """Cancel a run that has not started; running runs cannot be cancelled."""

        run = self._get_row(run_id)
        if run.status in (TestRunStatus.PENDING.value, TestRunStatus.QUEUED.value):
            run.status = TestRunStatus.CANCELLED
            self.session.flush()
            return _run_record(run, _profile_from_run(run))
        raise TestRunStateError(f"Cannot cancel a run in status '{run.status}'")

    def analyze(self, run_id: str) -> TestAnalysisReport:
        """Analyze a run's failures, correlated with its patch's changed files."""

        run = self._get_row(run_id)
        framework = TestFramework(run.framework)
        parsed = parse_test_output(
            framework,
            run.exit_code,
            run.stdout or "",
            run.stderr or "",
            max_output_chars=self.settings.testing_max_output_bytes,
        )
        patch_files: list[str] = []
        if run.patch_id:
            patch_files = list(
                self.session.scalars(
                    select(PatchFileChange.relative_path).where(
                        PatchFileChange.patch_id == run.patch_id
                    )
                )
            )
        return analyze_test_run(run, parsed, patch_files=patch_files)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _get_row(self, run_id: str) -> TestRun:
        run = self.session.get(TestRun, run_id)
        if run is None:
            raise TestRunNotFoundError("Test run was not found")
        return run

    def _validate_target(
        self,
        framework: TestFramework,
        mode: str,
        target: str | None,
        workspace_dir: Path,
    ) -> None:
        if mode == "all" or (mode == "discover" and target is None):
            return
        if target is None:
            raise InvalidInputError("A target is required for this execution mode")

        if any(char in _SHELL_METACHARS for char in target):
            raise InvalidInputError("Target must not contain shell metacharacters")
        if ".." in target:
            raise InvalidInputError("Target must not contain parent-directory segments")

        if framework is TestFramework.PYTEST:
            if mode in ("file", "directory"):
                from app.workspace.paths import normalize_relative_path

                normalized = normalize_relative_path(target)
                resolved = (workspace_dir / Path(*normalized.split("/"))).resolve(strict=False)
                try:
                    resolved.relative_to(workspace_dir.resolve())
                except ValueError as exc:
                    raise InvalidInputError("Target escapes the workspace") from exc
            elif mode == "node" and not _NODE_ID_PATTERN.fullmatch(target):
                raise InvalidInputError("Test node ID contains unsupported characters")
        else:  # unittest
            if mode == "module" and not _MODULE_PATTERN.fullmatch(target):
                raise InvalidInputError("Unittest module name is invalid")
            if mode == "discover" and target:
                from app.workspace.paths import normalize_relative_path

                normalize_relative_path(target)


def _run_record(run: TestRun, profile: CommandProfile) -> TestRunRecord:
    return TestRunRecord(
        run_id=run.id,
        task_id=run.task_id,
        workspace_id=run.workspace_id,
        patch_id=run.patch_id,
        framework=run.framework,
        command_profile=profile,
        status=run.status,
        exit_code=run.exit_code,
        started_at=run.started_at,
        completed_at=run.completed_at,
        duration_ms=run.duration_ms,
        stdout_truncated=run.stdout_truncated,
        stderr_truncated=run.stderr_truncated,
        sandbox_metadata=run.sandbox_metadata,
        failure_summary=run.failure_summary,
        error=run.error,
        created_at=run.created_at,
    )


def _profile_from_run(run: TestRun) -> CommandProfile:
    return CommandProfile.model_validate(run.command_profile)


def _failure_summary(status: TestRunStatus, parsed: ParsedTestResult) -> str | None:
    if status is TestRunStatus.PASSED:
        return f"{parsed.passed} passed"
    if status is TestRunStatus.TIMEOUT:
        return "timed out"
    if status is TestRunStatus.ERROR:
        return "execution error"
    return f"{parsed.failed} failed, {parsed.errors} errors"
