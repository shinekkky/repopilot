"""Unit tests for structured logging and context handling."""

from __future__ import annotations

import io
import json
import logging

import pytest
from app.core.logging import (
    JsonFormatter,
    TextFormatter,
    bind_log_context,
    configure_logging,
    get_log_context,
    is_sensitive_key,
    redact_sensitive_data,
    redact_text,
)

pytestmark = pytest.mark.unit


def _record(
    message: str,
    *,
    args: tuple[object, ...] = (),
    data: object | None = None,
) -> logging.LogRecord:
    record = logging.LogRecord(
        name="repopilot.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=args,
        exc_info=None,
    )
    if data is not None:
        record.data = data  # type: ignore[attr-defined]
    return record


@pytest.mark.parametrize(
    "key",
    ["api_key", "API-KEY", "password", "client_secret", "Authorization", "access_token"],
)
def test_sensitive_key_detection(key: str) -> None:
    assert is_sensitive_key(key) is True


@pytest.mark.parametrize("key", ["token_usage", "max_tokens", "username", "file_path"])
def test_non_sensitive_key_detection(key: str) -> None:
    assert is_sensitive_key(key) is False


def test_nested_sensitive_values_are_redacted_without_losing_shape() -> None:
    payload = {
        "api_key": "sk-live-secret",
        "nested": {"password": "hunter2", "safe": "visible"},
        "items": [{"refresh_token": "abc", "token_usage": 42}],
        "authorization": "Bearer top-secret",
    }

    redacted = redact_sensitive_data(payload)

    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["nested"]["password"] == "[REDACTED]"
    assert redacted["nested"]["safe"] == "visible"
    assert redacted["items"][0]["refresh_token"] == "[REDACTED]"
    assert redacted["items"][0]["token_usage"] == 42
    assert redacted["authorization"] == "[REDACTED]"


def test_free_text_secret_patterns_are_redacted() -> None:
    text = (
        "Authorization: Bearer abc.def.ghi password=hunter2 "
        "api_key=plain-secret sk-abcdefghijklmnop"
    )

    sanitized = redact_text(text)

    assert "abc.def.ghi" not in sanitized
    assert "hunter2" not in sanitized
    assert "plain-secret" not in sanitized
    assert "sk-abcdefghijklmnop" not in sanitized


def test_json_formatter_adds_context_and_redacts_payload() -> None:
    with bind_log_context(request_id="req-123", task_id="task-456"):
        rendered = JsonFormatter().format(
            _record(
                "api_key=%s",
                args=("sk-supersecret",),
                data={"password": "hunter2", "token_usage": 12},
            )
        )

    payload = json.loads(rendered)
    assert payload["request_id"] == "req-123"
    assert payload["task_id"] == "task-456"
    assert payload["level"] == "INFO"
    assert payload["data"]["password"] == "[REDACTED]"
    assert payload["data"]["token_usage"] == 12
    assert "sk-supersecret" not in rendered


def test_text_formatter_redacts_message() -> None:
    rendered = TextFormatter().format(_record("password=hunter2"))

    assert "hunter2" not in rendered
    assert "[REDACTED]" in rendered


def test_log_context_is_reset_after_scope() -> None:
    with bind_log_context(request_id="req-1", trace_id="trace-1"):
        assert get_log_context()["request_id"] == "req-1"
        assert get_log_context()["trace_id"] == "trace-1"

    assert get_log_context()["request_id"] is None
    assert get_log_context()["trace_id"] is None


def test_unknown_log_context_field_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported"), bind_log_context(user_id="not-supported"):
        pass


def test_configure_logging_replaces_only_managed_handlers() -> None:
    root_logger = logging.getLogger()
    original_handlers = list(root_logger.handlers)
    original_unmanaged = [
        handler
        for handler in original_handlers
        if not getattr(handler, "_repopilot_managed", False)
    ]
    stream = io.StringIO()

    try:
        configure_logging(level="INFO", log_format="json", stream=stream)
        configure_logging(level="INFO", log_format="json", stream=stream)

        managed = [
            handler
            for handler in root_logger.handlers
            if getattr(handler, "_repopilot_managed", False)
        ]
        assert len(managed) == 1
        assert all(handler in root_logger.handlers for handler in original_unmanaged)

        logging.getLogger("repopilot.test.emit").info("hello")
        assert '"message":"hello"' in stream.getvalue()
    finally:
        for handler in list(root_logger.handlers):
            if getattr(handler, "_repopilot_managed", False):
                root_logger.removeHandler(handler)
