"""Shared constants and enums used across RepoPilot."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

APP_NAME = "RepoPilot"
APP_VERSION = "0.1.0"
APP_DESCRIPTION = "Autonomous software engineering agent and evaluation platform"

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_API_PREFIX = "/api/v1"
REQUEST_ID_HEADER = "X-Request-ID"
REQUEST_ID_MAX_LENGTH = 128

SUPPORTED_SOURCE_SUFFIXES = frozenset(
    {
        ".c",
        ".cc",
        ".cfg",
        ".cpp",
        ".cxx",
        ".go",
        ".h",
        ".hpp",
        ".ini",
        ".java",
        ".js",
        ".json",
        ".jsx",
        ".md",
        ".py",
        ".pyi",
        ".rs",
        ".toml",
        ".ts",
        ".tsx",
        ".txt",
        ".yaml",
        ".yml",
    }
)

DEFAULT_EXCLUDED_DIRECTORIES = frozenset(
    {
        ".cache",
        ".eggs",
        ".git",
        ".hg",
        ".idea",
        ".mypy_cache",
        ".nox",
        ".pytest_cache",
        ".repopilot",
        ".ruff_cache",
        ".svn",
        ".tox",
        ".venv",
        ".vscode",
        "__pycache__",
        "artifacts",
        "build",
        "coverage",
        "data",
        "dist",
        "env",
        "node_modules",
        "site-packages",
        "venv",
    }
)

SENSITIVE_FILE_NAMES = frozenset(
    {
        ".env",
        ".netrc",
        ".npmrc",
        ".pypirc",
        "credentials.json",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "id_rsa",
        "secrets.json",
    }
)

SENSITIVE_FILE_SUFFIXES = frozenset(
    {
        ".cer",
        ".crt",
        ".der",
        ".key",
        ".keystore",
        ".p12",
        ".pem",
        ".pfx",
    }
)

SENSITIVE_FILE_MARKERS = (
    "credential",
    "private_key",
    "secret",
)

SENSITIVE_KEY_NAMES = frozenset(
    {
        "access_token",
        "api_key",
        "apikey",
        "authorization",
        "client_secret",
        "cookie",
        "credentials",
        "password",
        "passwd",
        "private_key",
        "refresh_token",
        "secret",
        "set_cookie",
        "token",
    }
)

SENSITIVE_KEY_SUFFIXES = (
    "_api_key",
    "_authorization",
    "_cookie",
    "_credential",
    "_credentials",
    "_password",
    "_private_key",
    "_secret",
    "_token",
)


class Environment(StrEnum):
    """Runtime environment names."""

    DEVELOPMENT = "development"
    TESTING = "testing"
    PRODUCTION = "production"


class LogFormat(StrEnum):
    """Supported log output formats."""

    JSON = "json"
    TEXT = "text"


class SandboxMode(StrEnum):
    """Execution isolation modes.

    ``subprocess`` is a restricted mode, not a complete security boundary.
    """

    SUBPROCESS = "subprocess"
    DOCKER = "docker"


class ErrorCategory(StrEnum):
    """Stable error categories for API responses, metrics, and traces."""

    AGENT = "agent"
    AUTHENTICATION = "authentication"
    CONFIGURATION = "configuration"
    CONFLICT = "conflict"
    DEPENDENCY = "dependency"
    EVALUATION = "evaluation"
    INTERNAL = "internal"
    LLM = "llm"
    NOT_FOUND = "not_found"
    PATCH = "patch"
    PERMISSION = "permission"
    REPOSITORY = "repository"
    REQUEST = "request"
    SANDBOX = "sandbox"
    TESTING = "testing"
    TOOL = "tool"
    VALIDATION = "validation"
    WORKSPACE = "workspace"
