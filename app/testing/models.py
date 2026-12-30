"""Persistence and presentation models for test discovery and execution.

Every test run is persisted to SQLite via SQLAlchemy; nothing test-related is
kept only in memory. Parsed per-test results are stored alongside the run so
that analysis and recovery can cite real, persisted evidence.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""

    return datetime.now(UTC)


class TestRunStatus(StrEnum):
    """Lifecycle states of a test run."""

    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    SANDBOX_UNAVAILABLE = "sandbox_unavailable"
    ERROR = "error"


class TestFramework(StrEnum):
    """Test frameworks supported by the execution engine."""

    PYTEST = "pytest"
    UNITTEST = "unittest"


class TestCaseStatus(StrEnum):
    """Status of one discovered/executed test case."""

    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ERROR = "error"


class FailureCategory(StrEnum):
    """Classification of a test failure's likely root cause."""

    ASSERTION_FAILURE = "assertion_failure"
    IMPORT_ERROR = "import_error"
    SYNTAX_ERROR = "syntax_error"
    TYPE_ERROR = "type_error"
    DEPENDENCY_ERROR = "dependency_error"
    TIMEOUT = "timeout"
    ENVIRONMENT_ERROR = "environment_error"
    COLLECTION_ERROR = "collection_error"
    UNKNOWN = "unknown"


class TestRun(Base):
    """One persisted test execution."""

    __tablename__ = "test_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    workspace_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    patch_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    framework: Mapped[str] = mapped_column(String(16), nullable=False)
    command_profile: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=TestRunStatus.PENDING)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    stdout: Mapped[str | None] = mapped_column(Text, nullable=True)
    stderr: Mapped[str | None] = mapped_column(Text, nullable=True)
    stdout_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stderr_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sandbox_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    failure_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    cases: Mapped[list[TestCaseResult]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="TestCaseResult.id",
    )


class TestCaseResult(Base):
    """One parsed test-case outcome within a run."""

    __tablename__ = "test_case_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("test_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    test_id: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(256), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    traceback_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_file: Mapped[str | None] = mapped_column(String(4096), nullable=True)
    source_line: Mapped[int | None] = mapped_column(Integer, nullable=True)

    run: Mapped[TestRun] = relationship(back_populates="cases")


class RecoveryStatus(StrEnum):
    """Lifecycle states of a recovery session."""

    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    EXHAUSTED = "exhausted"
    ERROR = "error"


class RecoverySession(Base):
    """Persisted state of one bounded fix-test recovery loop."""

    __tablename__ = "recovery_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    task: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=RecoveryStatus.AWAITING_APPROVAL,
    )
    round: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    current_patch_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    current_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    final_report: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )


class RecoverySessionRecord(BaseModel):
    """Public recovery-session metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str
    workspace_id: str
    task: str
    status: str
    round: int = Field(ge=1)
    max_rounds: int = Field(ge=1)
    current_patch_id: str | None = None
    current_run_id: str | None = None
    final_report: str | None = None
    created_at: datetime
    updated_at: datetime


class CommandProfile(BaseModel):
    """A server-built, allowlisted execution command (never a shell string)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    framework: TestFramework
    mode: Literal["all", "file", "directory", "node", "discover", "module"]
    target: str | None = None
    entrypoint: tuple[str, ...] = ()

    @field_validator("target")
    @classmethod
    def _target_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("target must not be blank")
        return normalized


class DiscoveryReport(BaseModel):
    """The result of test discovery, with evidence and confidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    framework: TestFramework | None = None
    test_files: tuple[str, ...] = ()
    test_directories: tuple[str, ...] = ()
    test_candidates: tuple[dict[str, Any], ...] = ()
    discovery_evidence: tuple[dict[str, Any], ...] = ()
    confidence: Literal["high", "medium", "low", "none"] = "none"
    warnings: tuple[str, ...] = ()


class ParsedTestResult(BaseModel):
    """A parsed, cross-validated test-run outcome."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    framework: TestFramework
    parse_status: Literal["parsed", "unknown"] = "unknown"
    total: int = Field(default=0, ge=0)
    passed: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    errors: int = Field(default=0, ge=0)
    warnings: int = Field(default=0, ge=0)
    failed_test_cases: tuple[dict[str, Any], ...] = ()
    exit_code_consistent: bool = True


class TestRunRecord(BaseModel):
    """Public test-run metadata without raw stdout/stderr."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    task_id: str | None = None
    workspace_id: str
    patch_id: str | None = None
    framework: str
    command_profile: CommandProfile
    status: str
    exit_code: int | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: float | None = None
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    sandbox_metadata: dict[str, Any] = Field(default_factory=dict)
    failure_summary: str | None = None
    error: str | None = None
    created_at: datetime


class TestRunLogs(BaseModel):
    """A test run's captured stdout and stderr."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False


class FailureFinding(BaseModel):
    """One failure analysis finding with evidence classification."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    test_id: str
    category: FailureCategory
    evidence_type: Literal["direct", "inference"] = "inference"
    error_type: str | None = None
    error_message: str | None = None
    source_file: str | None = None
    source_line: int | None = None
    related_patch_files: tuple[str, ...] = ()


class TestAnalysisReport(BaseModel):
    """Failure analysis report for one test run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    status: str
    exit_code: int | None = None
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    errors: int = 0
    findings: tuple[FailureFinding, ...] = ()
    summary: str = ""
