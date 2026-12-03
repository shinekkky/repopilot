"""Structured logging with request context and secret redaction."""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any, TextIO

from app.core.constants import (
    SENSITIVE_KEY_NAMES,
    SENSITIVE_KEY_SUFFIXES,
    LogFormat,
)

_REQUEST_ID: ContextVar[str | None] = ContextVar("request_id", default=None)
_TASK_ID: ContextVar[str | None] = ContextVar("task_id", default=None)
_TRACE_ID: ContextVar[str | None] = ContextVar("trace_id", default=None)

_CONTEXT_VARS: dict[str, ContextVar[str | None]] = {
    "request_id": _REQUEST_ID,
    "task_id": _TASK_ID,
    "trace_id": _TRACE_ID,
}

_STANDARD_LOG_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "module",
        "msecs",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)

_SECRET_ASSIGNMENT_PATTERN = re.compile(
    r"(?i)\b("
    r"api[_-]?key|authorization|password|passwd|private[_-]?key|secret|"
    r"access[_-]?token|refresh[_-]?token"
    r")\b(\s*[:=]\s*)([^\n,}&]+)"
)
_BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_OPENAI_STYLE_KEY_PATTERN = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")


def _normalized_key(key: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")


def is_sensitive_key(key: object) -> bool:
    """Return whether a field name indicates a secret value."""

    normalized = _normalized_key(key)
    if normalized in SENSITIVE_KEY_NAMES:
        return True
    return normalized.endswith(SENSITIVE_KEY_SUFFIXES)


def redact_sensitive_data(value: Any, *, key: object | None = None) -> Any:
    """Recursively redact values whose keys look secret-bearing.

    The function preserves container shape and non-sensitive fields such as
    ``token_usage`` so observability remains useful.
    """

    if key is not None and is_sensitive_key(key):
        return "[REDACTED]"
    if isinstance(value, Mapping):
        return {
            item_key: redact_sensitive_data(item_value, key=item_key)
            for item_key, item_value in value.items()
        }
    if isinstance(value, list):
        return [redact_sensitive_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_sensitive_data(item) for item in value)
    if isinstance(value, set):
        return {redact_sensitive_data(item) for item in value}
    if isinstance(value, str):
        return redact_text(value)
    return value


def redact_text(value: str) -> str:
    """Redact common secret forms embedded in free-form text."""

    sanitized = _BEARER_PATTERN.sub("Bearer [REDACTED]", value)
    sanitized = _SECRET_ASSIGNMENT_PATTERN.sub(r"\1\2[REDACTED]", sanitized)
    return _OPENAI_STYLE_KEY_PATTERN.sub("[REDACTED]", sanitized)


def get_log_context() -> dict[str, str | None]:
    """Return the active logging context."""

    return {name: context_var.get() for name, context_var in _CONTEXT_VARS.items()}


def get_request_id() -> str | None:
    """Return the active request ID, if any."""

    return _REQUEST_ID.get()


@contextmanager
def bind_log_context(**values: str | None) -> Iterator[None]:
    """Bind request/task/trace identifiers for nested log records."""

    tokens: list[tuple[ContextVar[str | None], Token[str | None]]] = []
    try:
        for name, value in values.items():
            context_var = _CONTEXT_VARS.get(name)
            if context_var is None:
                raise ValueError(f"Unsupported log context field: {name}")
            if value is not None:
                tokens.append((context_var, context_var.set(value)))
        yield
    finally:
        for context_var, token in reversed(tokens):
            context_var.reset(token)


def _utc_timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _record_extras(record: logging.LogRecord) -> dict[str, Any]:
    return {
        key: value
        for key, value in record.__dict__.items()
        if key not in _STANDARD_LOG_RECORD_ATTRS and not key.startswith("_")
    }


class JsonFormatter(logging.Formatter):
    """Render one JSON object per log record."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": _utc_timestamp(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }
        for name, value in get_log_context().items():
            if value is not None:
                payload[name] = value

        extras = _record_extras(record)
        if extras:
            data = extras.get("data") if set(extras) == {"data"} else extras
            payload["data"] = redact_sensitive_data(data)

        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        if record.stack_info:
            payload["stack"] = redact_text(self.formatStack(record.stack_info))

        return json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":"))


class TextFormatter(logging.Formatter):
    """Render human-readable logs while keeping context and redaction."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = _utc_timestamp()
        context = " ".join(
            f"{name}={value}" for name, value in get_log_context().items() if value is not None
        )
        context_suffix = f" [{context}]" if context else ""
        message = redact_text(record.getMessage())
        rendered = f"{timestamp} {record.levelname:<8} {record.name}{context_suffix}: {message}"

        extras = _record_extras(record)
        if extras:
            rendered = f"{rendered} {redact_text(json.dumps(extras, default=str))}"
        if record.exc_info:
            rendered = f"{rendered}\n{redact_text(self.formatException(record.exc_info))}"
        return rendered


def configure_logging(
    *,
    level: str = "INFO",
    log_format: LogFormat | str = LogFormat.JSON,
    stream: TextIO | None = None,
) -> None:
    """Install a managed root handler exactly once per process call site.

    Existing non-RepoPilot handlers (for example, pytest capture handlers) are
    preserved. Repeated application creation replaces only RepoPilot handlers.
    """

    normalized_level = level.strip().upper()
    if normalized_level == "WARN":
        normalized_level = "WARNING"
    numeric_level = getattr(logging, normalized_level, None)
    if not isinstance(numeric_level, int):
        raise ValueError(f"Invalid log level: {level}")

    resolved_format = LogFormat(log_format)
    formatter: logging.Formatter = (
        JsonFormatter() if resolved_format is LogFormat.JSON else TextFormatter()
    )

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(formatter)
    handler.setLevel(logging.NOTSET)
    handler._repopilot_managed = True  # type: ignore[attr-defined]

    root_logger = logging.getLogger()
    for existing_handler in list(root_logger.handlers):
        if getattr(existing_handler, "_repopilot_managed", False):
            root_logger.removeHandler(existing_handler)
    root_logger.addHandler(handler)
    root_logger.setLevel(numeric_level)


def get_logger(name: str) -> logging.Logger:
    """Return a named application logger."""

    return logging.getLogger(name)
