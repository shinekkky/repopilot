"""Unit tests for the unified ToolResult payload."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path

import pytest
from app.core.exceptions import (
    RepoPilotError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolOutputTooLargeError,
    ToolPermissionDeniedError,
    ToolTimeoutError,
    ToolValidationError,
)
from app.repository.models import Repository
from app.tools.result import ToolErrorCode, ToolErrorDetail, ToolResult
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

pytestmark = pytest.mark.unit


class Color(Enum):
    """Simple non-string enum used to verify normalization."""

    RED = "red"


class DatePayload(BaseModel):
    """Nested Pydantic payload used to verify recursive normalization."""

    model_config = ConfigDict(extra="forbid")

    when: datetime
    path: Path
    label: str = Field(min_length=1)


def _error(code: ToolErrorCode = ToolErrorCode.TOOL_EXECUTION_ERROR) -> ToolErrorDetail:
    return ToolErrorDetail(
        code=code,
        message="Tool execution failed",
        retryable=False,
        details={"reason": "test"},
    )


def test_success_result_structure() -> None:
    result = ToolResult(
        tool_name="search_code",
        success=True,
        data={"results": [{"file_path": "app/main.py"}]},
        execution_time_ms=12.5,
        metadata={"result_count": 1},
    )

    assert result.success is True
    assert result.error is None
    assert result.data == {"results": [{"file_path": "app/main.py"}]}
    assert result.execution_time_ms == 12.5
    assert result.truncated is False
    assert result.metadata == {"result_count": 1}


def test_success_result_may_have_null_data() -> None:
    result = ToolResult(tool_name="noop", success=True, data=None, execution_time_ms=0)

    assert result.data is None
    assert result.error is None


def test_failure_result_structure() -> None:
    error = _error()
    result = ToolResult(
        tool_name="search_code",
        success=False,
        error=error,
        execution_time_ms=3.0,
    )

    assert result.success is False
    assert result.data is None
    assert result.error == error


def test_success_result_rejects_error_payload() -> None:
    with pytest.raises(ValidationError, match="must not contain an error"):
        ToolResult(
            tool_name="search_code",
            success=True,
            data={"results": []},
            error=_error(),
            execution_time_ms=1.0,
        )


def test_failure_result_requires_error_payload() -> None:
    with pytest.raises(ValidationError, match="must contain an error"):
        ToolResult(tool_name="search_code", success=False, execution_time_ms=1.0)


def test_failure_result_rejects_data_payload() -> None:
    with pytest.raises(ValidationError, match="must not contain data"):
        ToolResult(
            tool_name="search_code",
            success=False,
            data={"results": []},
            error=_error(),
            execution_time_ms=1.0,
        )


@pytest.mark.parametrize("execution_time", [-0.001, -1.0, float("nan"), float("inf")])
def test_invalid_execution_time_is_rejected(execution_time: float) -> None:
    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="search_code",
            success=True,
            data={},
            execution_time_ms=execution_time,
        )


def test_zero_execution_time_is_allowed() -> None:
    result = ToolResult(tool_name="search_code", success=True, execution_time_ms=0)

    assert result.execution_time_ms == 0


def test_result_is_json_serializable() -> None:
    result = ToolResult(
        tool_name="search_code",
        success=True,
        data={"when": datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)},
        execution_time_ms=1.25,
        metadata={"path": Path("src/app.py")},
    )

    dumped = result.model_dump(mode="json")
    serialized = json.dumps(dumped)

    assert dumped["data"]["when"] == "2024-01-02T03:04:05+00:00"
    assert dumped["metadata"]["path"] == "src/app.py"
    assert '"execution_time_ms": 1.25' in serialized


def test_datetime_values_are_converted_to_iso_strings() -> None:
    result = ToolResult(
        tool_name="search_code",
        success=True,
        data={"created_at": datetime(2024, 5, 6, tzinfo=UTC)},
        execution_time_ms=1,
    )

    assert result.data == {"created_at": "2024-05-06T00:00:00+00:00"}


def test_relative_paths_are_converted_to_posix_strings() -> None:
    result = ToolResult(
        tool_name="read_file",
        success=True,
        data={"path": Path("src") / "app.py"},
        execution_time_ms=1,
    )

    assert result.data == {"path": "src/app.py"}


@pytest.mark.parametrize(
    "path",
    [Path.cwd() / "secret.txt", Path("../outside.py")],
)
def test_unsafe_paths_are_rejected(path: Path) -> None:
    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="read_file",
            success=True,
            data={"path": path},
            execution_time_ms=1,
        )


def test_enum_values_are_normalized() -> None:
    result = ToolResult(
        tool_name="search_code",
        success=True,
        data={"color": Color.RED},
        execution_time_ms=1,
    )

    assert result.data == {"color": "red"}


def test_sets_and_tuples_are_normalized_to_lists() -> None:
    result = ToolResult(
        tool_name="search_code",
        success=True,
        data={"set_values": {2, 1}, "tuple_values": (1, 2)},
        execution_time_ms=1,
    )

    assert sorted(result.data["set_values"]) == [1, 2]
    assert result.data["tuple_values"] == [1, 2]


def test_boolean_and_finite_float_values_are_preserved() -> None:
    result = ToolResult(
        tool_name="search_code",
        success=True,
        data={"enabled": True, "score": 0.75},
        execution_time_ms=1,
    )

    assert result.data == {"enabled": True, "score": 0.75}


def test_non_finite_float_values_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="search_code",
            success=True,
            data={"value": float("nan")},
            execution_time_ms=1,
        )


def test_nested_pydantic_payloads_are_normalized() -> None:
    payload = DatePayload(
        when=datetime(2024, 1, 1, tzinfo=UTC),
        path=Path("src/app.py"),
        label="demo",
    )

    result = ToolResult(
        tool_name="read_file",
        success=True,
        data=payload,
        execution_time_ms=1,
    )

    assert result.data == {
        "when": "2024-01-01T00:00:00+00:00",
        "path": "src/app.py",
        "label": "demo",
    }


def test_absolute_path_inside_nested_model_is_rejected() -> None:
    payload = DatePayload(
        when=datetime(2024, 1, 1, tzinfo=UTC),
        path=Path.cwd() / "secret.txt",
        label="demo",
    )

    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="read_file",
            success=True,
            data=payload,
            execution_time_ms=1,
        )


def test_non_string_mapping_keys_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="search_code",
            success=True,
            data={1: "value"},
            execution_time_ms=1,
        )


def test_bytes_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="search_code",
            success=True,
            data=b"raw bytes",
            execution_time_ms=1,
        )


def test_orm_objects_are_rejected() -> None:
    repository = Repository(id="repo-1", root_path="C:/repo", display_name="repo")

    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="search_code",
            success=True,
            data={"repository": repository},
            execution_time_ms=1,
        )


def test_session_objects_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="search_code",
            success=True,
            data={"session": Session()},
            execution_time_ms=1,
        )


def test_exception_objects_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="search_code",
            success=True,
            data={"error": ValueError("boom")},
            execution_time_ms=1,
        )


def test_arbitrary_objects_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="search_code",
            success=True,
            data={"object": object()},
            execution_time_ms=1,
        )


def test_metadata_must_be_a_mapping() -> None:
    with pytest.raises(ValidationError, match="metadata must be a mapping"):
        ToolResult(
            tool_name="search_code",
            success=True,
            data={},
            execution_time_ms=1,
            metadata=[1, 2],  # type: ignore[arg-type]
        )


def test_metadata_values_are_normalized() -> None:
    result = ToolResult(
        tool_name="search_code",
        success=True,
        data={},
        execution_time_ms=1,
        metadata={"when": datetime(2024, 1, 1, tzinfo=UTC), "path": Path("src/app.py")},
    )

    assert result.metadata == {
        "when": "2024-01-01T00:00:00+00:00",
        "path": "src/app.py",
    }


def test_truncated_flag_is_preserved() -> None:
    result = ToolResult(
        tool_name="build_context",
        success=True,
        data={"context": "..."},
        execution_time_ms=1,
        truncated=True,
    )

    assert result.truncated is True
    assert result.model_dump(mode="json")["truncated"] is True


def test_blank_tool_name_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolResult(tool_name="   ", success=True, execution_time_ms=1)


def test_unknown_result_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolResult(
            tool_name="search_code",
            success=True,
            execution_time_ms=1,
            unexpected=True,  # type: ignore[call-arg]
        )


def test_error_detail_structure() -> None:
    error = ToolErrorDetail(
        code=ToolErrorCode.TOOL_TIMEOUT,
        message="Tool timed out",
        retryable=True,
        details={"timeout_seconds": 5},
    )

    assert error.code is ToolErrorCode.TOOL_TIMEOUT
    assert error.retryable is True
    assert error.details == {"timeout_seconds": 5}


@pytest.mark.parametrize("message", ["", "   "])
def test_error_detail_requires_a_non_blank_message(message: str) -> None:
    with pytest.raises(ValidationError):
        ToolErrorDetail(code=ToolErrorCode.INTERNAL_ERROR, message=message)


def test_error_detail_details_are_normalized() -> None:
    error = ToolErrorDetail(
        code=ToolErrorCode.TOOL_EXECUTION_ERROR,
        message="failed",
        details={"when": datetime(2024, 1, 1, tzinfo=UTC), "path": Path("src/app.py")},
    )

    assert error.details == {
        "when": "2024-01-01T00:00:00+00:00",
        "path": "src/app.py",
    }


def test_error_detail_details_must_be_a_mapping() -> None:
    with pytest.raises(ValidationError):
        ToolErrorDetail(
            code=ToolErrorCode.INTERNAL_ERROR,
            message="failed",
            details=[1, 2],  # type: ignore[arg-type]
        )


def test_error_detail_rejects_unsafe_path() -> None:
    with pytest.raises(ValidationError):
        ToolErrorDetail(
            code=ToolErrorCode.TOOL_EXECUTION_ERROR,
            message="failed",
            details={"path": Path.cwd() / "secret.txt"},
        )


def test_error_detail_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        ToolErrorDetail(
            code=ToolErrorCode.INTERNAL_ERROR,
            message="failed",
            unexpected=True,  # type: ignore[call-arg]
        )


def test_error_detail_defaults_are_not_shared() -> None:
    first = ToolErrorDetail(code=ToolErrorCode.INTERNAL_ERROR, message="first")
    second = ToolErrorDetail(code=ToolErrorCode.INTERNAL_ERROR, message="second")

    first.details["leak"] = True

    assert second.details == {}


def test_error_codes_are_stable() -> None:
    expected = {
        "tool_not_found",
        "tool_validation_error",
        "tool_permission_denied",
        "tool_timeout",
        "tool_execution_error",
        "tool_output_too_large",
        "internal_error",
    }

    assert {code.value for code in ToolErrorCode} == expected


@pytest.mark.parametrize(
    ("code", "error_type"),
    [
        (ToolErrorCode.TOOL_NOT_FOUND, ToolNotFoundError),
        (ToolErrorCode.TOOL_VALIDATION_ERROR, ToolValidationError),
        (ToolErrorCode.TOOL_PERMISSION_DENIED, ToolPermissionDeniedError),
        (ToolErrorCode.TOOL_TIMEOUT, ToolTimeoutError),
        (ToolErrorCode.TOOL_EXECUTION_ERROR, ToolExecutionError),
        (ToolErrorCode.TOOL_OUTPUT_TOO_LARGE, ToolOutputTooLargeError),
        (ToolErrorCode.INTERNAL_ERROR, RepoPilotError),
    ],
)
def test_result_error_codes_match_exception_codes(
    code: ToolErrorCode,
    error_type: type[RepoPilotError],
) -> None:
    assert error_type.code == code.value
