"""Application configuration loaded from environment variables and .env.

All settings use the ``REPOPILOT_`` prefix. Secrets are represented with
Pydantic's ``SecretStr`` and must not be included in logs, API responses, or
execution traces.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.core.constants import (
    APP_NAME,
    DEFAULT_API_PREFIX,
    PROJECT_ROOT,
    Environment,
    LogFormat,
    SandboxMode,
)

_VALID_LOG_LEVELS = frozenset({"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"})


class Settings(BaseSettings):
    """Typed process configuration.

    Relative database and workspace paths are resolved against the project
    root rather than the process working directory. This keeps CLI, tests, and
    the API server consistent when launched from different directories.
    """

    model_config = SettingsConfigDict(
        env_prefix="REPOPILOT_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        case_sensitive=False,
        extra="ignore",
        validate_default=True,
    )

    app_name: str = APP_NAME
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False

    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    api_prefix: str = DEFAULT_API_PREFIX

    log_level: str = "INFO"
    log_format: LogFormat = LogFormat.JSON

    database_url: str = f"sqlite:///{(PROJECT_ROOT / 'data' / 'repopilot.db').as_posix()}"
    workspace_root: Path = PROJECT_ROOT / "data" / "workspaces"

    repository_max_files: int = Field(default=5000, ge=1, le=100_000)
    repository_max_file_bytes: int = Field(default=1_000_000, ge=1024, le=100_000_000)
    repository_max_scan_depth: int = Field(default=40, ge=0, le=500)
    repository_default_search_limit: int = Field(default=10, ge=1, le=100)
    repository_max_search_limit: int = Field(default=50, ge=1, le=500)
    repository_context_token_budget: int = Field(default=4000, ge=128, le=100_000)
    repository_max_context_token_budget: int = Field(default=50_000, ge=256, le=1_000_000)

    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: SecretStr | None = None
    llm_model: str = "gpt-4.1-mini"
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    llm_max_retries: int = Field(default=2, ge=0, le=10)

    agent_max_steps: int = Field(default=30, ge=1, le=200)
    agent_max_tool_calls: int = Field(default=20, ge=1, le=200)
    agent_max_context_chars: int = Field(default=200_000, ge=1, le=10_000_000)
    agent_task_timeout_seconds: int = Field(default=900, ge=10, le=7200)
    tool_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    tool_max_output_chars: int = Field(default=200_000, ge=1, le=10_000_000)

    workspace_max_files: int = Field(default=5000, ge=1, le=100_000)
    workspace_max_file_bytes: int = Field(default=1_000_000, ge=1024, le=100_000_000)
    workspace_max_total_bytes: int = Field(default=200_000_000, ge=1024, le=10_000_000_000)
    patch_max_files: int = Field(default=100, ge=1, le=10_000)
    patch_max_file_bytes: int = Field(default=1_000_000, ge=1024, le=100_000_000)
    patch_max_total_bytes: int = Field(default=10_000_000, ge=1024, le=1_000_000_000)

    sandbox_mode: SandboxMode = SandboxMode.SUBPROCESS
    sandbox_network_enabled: bool = False
    sandbox_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    sandbox_max_output_bytes: int = Field(default=1_000_000, ge=1024, le=100_000_000)
    sandbox_max_memory_mb: int = Field(default=512, ge=64, le=32_768)
    sandbox_max_cpu_seconds: int = Field(default=60, ge=1, le=3600)
    sandbox_max_pids: int = Field(default=128, ge=1, le=4096)

    # Test execution is disabled until the user enables it and a real container
    # runtime is available. The sandbox never falls back to host execution.
    testing_execution_enabled: bool = False
    testing_image: str = "python:3.11-slim"
    testing_max_duration_seconds: int = Field(default=600, ge=10, le=7200)
    testing_max_output_bytes: int = Field(default=1_000_000, ge=1024, le=100_000_000)
    testing_max_concurrent_runs: int = Field(default=1, ge=1, le=64)
    testing_max_test_files: int = Field(default=1000, ge=1, le=10_000)

    recovery_max_rounds: int = Field(default=3, ge=1, le=10)
    recovery_max_test_runs: int = Field(default=10, ge=1, le=100)

    @field_validator("api_prefix")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("api_prefix must not be empty")
        if not value.startswith("/"):
            raise ValueError("api_prefix must start with '/'")
        if value == "/":
            return value
        return f"/{value.strip('/')}"

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized == "WARN":
            normalized = "WARNING"
        if normalized not in _VALID_LOG_LEVELS:
            allowed = ", ".join(sorted(_VALID_LOG_LEVELS))
            raise ValueError(f"log_level must be one of: {allowed}")
        return normalized

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        value = value.strip()
        try:
            url = make_url(value)
        except ArgumentError as exc:
            raise ValueError("database_url is not a valid SQLAlchemy URL") from exc

        if url.get_backend_name() != "sqlite":
            raise ValueError("Only SQLite database URLs are supported in the current version")
        if not url.database:
            raise ValueError("SQLite database_url must include a database path")
        if url.database == ":memory:":
            return value

        database_path = Path(url.database)
        if not database_path.is_absolute():
            database_path = PROJECT_ROOT / database_path
        database_path = database_path.expanduser().resolve()
        return url.set(database=database_path.as_posix()).render_as_string(hide_password=False)

    @field_validator("workspace_root")
    @classmethod
    def validate_workspace_root(cls, value: Path) -> Path:
        path = value.expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        path = path.resolve()
        if path == Path(path.anchor):
            raise ValueError("workspace_root must not be a filesystem root")
        return path

    @field_validator("llm_base_url")
    @classmethod
    def validate_llm_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value:
            return value
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("llm_base_url must be an absolute HTTP(S) URL")
        return value

    @field_validator("llm_api_key", mode="before")
    @classmethod
    def empty_api_key_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("testing_image")
    @classmethod
    def validate_testing_image(cls, value: str) -> str:
        image = value.strip()
        if not image:
            raise ValueError("testing_image must not be blank")
        if any(char in image for char in ";&|`$<>\\\"' \t\n"):
            raise ValueError("testing_image must be a plain image reference")
        return image

    @property
    def database_path(self) -> Path | None:
        """Return the resolved SQLite file path, or ``None`` for in-memory DBs."""

        database = make_url(self.database_url).database
        if not database or database == ":memory:":
            return None
        return Path(database)

    @property
    def llm_enabled(self) -> bool:
        """Whether a model API key has been configured."""

        return self.llm_api_key is not None

    def ensure_runtime_directories(self) -> None:
        """Create local runtime directories required by the application."""

        self.workspace_root.mkdir(parents=True, exist_ok=True)
        database_path = self.database_path
        if database_path is not None:
            database_path.parent.mkdir(parents=True, exist_ok=True)

    def safe_summary(self) -> dict[str, object]:
        """Return configuration safe for logs, traces, and diagnostics."""

        return {
            "environment": self.environment.value,
            "debug": self.debug,
            "api_host": self.api_host,
            "api_port": self.api_port,
            "api_prefix": self.api_prefix,
            "log_level": self.log_level,
            "log_format": self.log_format.value,
            "database_url": self.database_url,
            "workspace_root": str(self.workspace_root),
            "repository_max_files": self.repository_max_files,
            "repository_max_file_bytes": self.repository_max_file_bytes,
            "repository_max_scan_depth": self.repository_max_scan_depth,
            "repository_default_search_limit": self.repository_default_search_limit,
            "repository_max_search_limit": self.repository_max_search_limit,
            "repository_context_token_budget": self.repository_context_token_budget,
            "repository_max_context_token_budget": self.repository_max_context_token_budget,
            "llm_base_url": self.llm_base_url,
            "llm_model": self.llm_model,
            "llm_api_key_configured": self.llm_enabled,
            "llm_timeout_seconds": self.llm_timeout_seconds,
            "llm_max_retries": self.llm_max_retries,
            "agent_max_steps": self.agent_max_steps,
            "agent_max_tool_calls": self.agent_max_tool_calls,
            "agent_max_context_chars": self.agent_max_context_chars,
            "agent_task_timeout_seconds": self.agent_task_timeout_seconds,
            "tool_timeout_seconds": self.tool_timeout_seconds,
            "tool_max_output_chars": self.tool_max_output_chars,
            "workspace_max_files": self.workspace_max_files,
            "workspace_max_file_bytes": self.workspace_max_file_bytes,
            "workspace_max_total_bytes": self.workspace_max_total_bytes,
            "patch_max_files": self.patch_max_files,
            "patch_max_file_bytes": self.patch_max_file_bytes,
            "patch_max_total_bytes": self.patch_max_total_bytes,
            "sandbox_mode": self.sandbox_mode.value,
            "sandbox_network_enabled": self.sandbox_network_enabled,
            "sandbox_timeout_seconds": self.sandbox_timeout_seconds,
            "sandbox_max_output_bytes": self.sandbox_max_output_bytes,
            "sandbox_max_memory_mb": self.sandbox_max_memory_mb,
            "sandbox_max_cpu_seconds": self.sandbox_max_cpu_seconds,
            "sandbox_max_pids": self.sandbox_max_pids,
            "testing_execution_enabled": self.testing_execution_enabled,
            "testing_image": self.testing_image,
            "testing_max_duration_seconds": self.testing_max_duration_seconds,
            "testing_max_output_bytes": self.testing_max_output_bytes,
            "testing_max_concurrent_runs": self.testing_max_concurrent_runs,
            "testing_max_test_files": self.testing_max_test_files,
            "recovery_max_rounds": self.recovery_max_rounds,
            "recovery_max_test_runs": self.recovery_max_test_runs,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance."""

    return Settings()


def clear_settings_cache() -> None:
    """Clear the cached settings instance (useful in tests and reload flows)."""

    get_settings.cache_clear()
