"""Unified, JSON-compatible tool result payloads.

The result-level error payload is named :class:`ToolErrorDetail` because the
project already uses ``ToolError`` for the exception type in
:mod:`app.core.exceptions`. Keeping the names distinct avoids a collision
between the exception hierarchy and the serializable result contract.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date, datetime, time
from enum import Enum, StrEnum
from pathlib import PurePath
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ToolErrorCode(StrEnum):
    """Stable error codes used by tool execution results."""

    TOOL_NOT_FOUND = "tool_not_found"
    TOOL_VALIDATION_ERROR = "tool_validation_error"
    TOOL_PERMISSION_DENIED = "tool_permission_denied"
    TOOL_TIMEOUT = "tool_timeout"
    TOOL_EXECUTION_ERROR = "tool_execution_error"
    TOOL_OUTPUT_TOO_LARGE = "tool_output_too_large"
    INTERNAL_ERROR = "internal_error"


def _normalize_json_value(value: Any, *, path: str) -> Any:
    """Return a JSON-compatible copy of ``value``.

    The conversion is deliberately strict: unsupported objects are rejected
    instead of being passed through ``str()``. This prevents ORM entities,
    sessions, services, exceptions, or arbitrary objects from reaching an LLM
    payload.
    """

    if value is None:
        return None
    if isinstance(value, Enum):
        return _normalize_json_value(value.value, path=path)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite float")
        return value
    if isinstance(value, str):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, PurePath):
        if value.is_absolute() or getattr(value, "drive", ""):
            raise ValueError(f"{path} must not contain an absolute path")
        if any(part == ".." for part in value.parts):
            raise ValueError(f"{path} must not contain parent-directory segments")
        return value.as_posix()
    if isinstance(value, BaseModel):
        try:
            dumped = value.model_dump(mode="python")
        except Exception as exc:
            raise ValueError(f"{path} is not JSON serializable") from exc
        return _normalize_json_value(dumped, path=path)
    if isinstance(value, Exception):
        raise ValueError(f"{path} must not contain an exception object")
    if isinstance(value, Mapping):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{path} mapping keys must be strings")
            normalized[key] = _normalize_json_value(item, path=f"{path}.{key}")
        return normalized
    if isinstance(value, (list, tuple)):
        return [
            _normalize_json_value(item, path=f"{path}[{index}]") for index, item in enumerate(value)
        ]
    if isinstance(value, (set, frozenset)):
        return [
            _normalize_json_value(item, path=f"{path}[{index}]") for index, item in enumerate(value)
        ]
    if hasattr(value, "_sa_instance_state"):
        raise ValueError(f"{path} must not contain ORM objects")
    raise ValueError(f"{path} contains non-JSON-compatible type: {type(value).__name__}")


def normalize_json_value(value: Any, *, path: str = "data") -> Any:
    """Return a JSON-compatible copy of ``value`` (public normalization API).

    Executors call this before applying output-size limits so that only strict,
    safe payloads ever enter a :class:`ToolResult`.
    """

    return _normalize_json_value(value, path=path)


class ToolErrorDetail(BaseModel):
    """Serializable error payload attached to a failed :class:`ToolResult`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: ToolErrorCode
    message: str = Field(min_length=1)
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("message")
    @classmethod
    def _message_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("message must not be blank")
        return normalized

    @field_validator("details", mode="before")
    @classmethod
    def _details_must_be_json_object(cls, value: object) -> dict[str, Any]:
        normalized = _normalize_json_value(value, path="details")
        if not isinstance(normalized, dict):
            raise ValueError("details must be a mapping with string keys")
        return normalized


class ToolResult(BaseModel):
    """Uniform result returned by every RepoPilot tool execution.

    ``data`` and ``metadata`` are normalized to JSON-compatible values. A
    successful result has no ``error``; a failed result has no ``data`` and must
    carry a :class:`ToolErrorDetail`.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_name: str = Field(min_length=1)
    success: bool
    data: Any | None = None
    error: ToolErrorDetail | None = None
    execution_time_ms: float = Field(ge=0)
    truncated: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    execution_id: str = Field(default_factory=lambda: uuid4().hex)

    @field_validator("execution_id")
    @classmethod
    def _execution_id_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("execution_id must not be blank")
        return normalized

    @field_validator("tool_name")
    @classmethod
    def _tool_name_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("tool_name must not be blank")
        return normalized

    @field_validator("data", mode="before")
    @classmethod
    def _data_must_be_json_compatible(cls, value: object) -> object:
        return _normalize_json_value(value, path="data")

    @field_validator("metadata", mode="before")
    @classmethod
    def _metadata_must_be_json_object(cls, value: object) -> dict[str, Any]:
        normalized = _normalize_json_value(value, path="metadata")
        if not isinstance(normalized, dict):
            raise ValueError("metadata must be a mapping with string keys")
        return normalized

    @field_validator("execution_time_ms")
    @classmethod
    def _execution_time_must_be_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("execution_time_ms must be finite")
        return value

    @model_validator(mode="after")
    def _validate_success_and_error(self) -> ToolResult:
        if self.success:
            if self.error is not None:
                raise ValueError("A successful tool result must not contain an error")
            return self
        if self.error is None:
            raise ValueError("A failed tool result must contain an error")
        if self.data is not None:
            raise ValueError("A failed tool result must not contain data")
        return self
