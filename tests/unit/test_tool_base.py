"""Unit tests for the BaseTool contract and schema export."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal

import pytest
from app.core.constants import ErrorCategory
from app.core.exceptions import (
    InvalidInputError,
    PermissionDeniedError,
    ToolError,
    ToolPermissionDeniedError,
    ToolRegistrationError,
    ToolValidationError,
)
from app.tools.base import BaseTool, ToolPermission
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService


pytestmark = pytest.mark.unit


class SearchArgs(BaseModel):
    """Argument model reused by several contract tests."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, description="Search query")
    limit: int = Field(default=10, ge=1, le=50, description="Maximum results")
    mode: Literal["keyword", "hybrid"] = Field(
        default="keyword",
        description="Retrieval mode",
    )


class NestedOptions(BaseModel):
    """Nested argument structure used to exercise ``$defs`` export."""

    include_docstrings: bool = Field(default=False, description="Include docstrings")


class NestedArgs(BaseModel):
    """Argument model with a nested Pydantic model."""

    query: str = Field(description="Query")
    options: NestedOptions = Field(description="Nested options")


class EchoTool(BaseTool):
    """Concrete tool used to verify the contract."""

    name = "echo"
    description = "Echo validated arguments for contract tests."
    args_model = SearchArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        return args.model_dump()


class NestedTool(BaseTool):
    """Concrete tool with a nested argument model."""

    name = "nested"
    description = "Exercise nested JSON schema generation."
    args_model = NestedArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        return args.model_dump()


def _tool_namespace(**overrides: object) -> dict[str, object]:
    namespace: dict[str, object] = {
        "name": "valid_tool",
        "description": "A test tool.",
        "args_model": SearchArgs,
        "run": lambda self, args, service: None,
    }
    namespace.update(overrides)
    return namespace


def _function_schema() -> dict[str, object]:
    schema = EchoTool.json_schema()
    function = schema["function"]
    assert isinstance(function, dict)
    return function


def _parameters() -> dict[str, object]:
    parameters = _function_schema()["parameters"]
    assert isinstance(parameters, dict)
    return parameters


def test_valid_tool_subclass_can_be_instantiated() -> None:
    tool = EchoTool()

    assert isinstance(tool, BaseTool)
    assert tool.name == "echo"
    assert tool.permission is ToolPermission.READ


def test_valid_tool_with_explicit_limits_is_accepted() -> None:
    class BoundedTool(BaseTool):
        name = "bounded"
        description = "A tool with explicit limits."
        args_model = SearchArgs
        timeout_seconds = 2.5
        max_output_chars = 1000

        def run(self, args: BaseModel, service: RepositoryService) -> object:
            return args.model_dump()

    tool = BoundedTool()

    assert tool.timeout_seconds == 2.5
    assert tool.max_output_chars == 1000


def test_base_tool_is_abstract() -> None:
    with pytest.raises(TypeError):
        BaseTool()  # type: ignore[abstract]


def test_tool_without_run_cannot_be_instantiated() -> None:
    class NoRunTool(BaseTool):
        name = "no_run"
        description = "A tool without a run implementation."
        args_model = SearchArgs

    with pytest.raises(TypeError):
        NoRunTool()  # type: ignore[abstract]


def test_missing_name_is_rejected() -> None:
    namespace = _tool_namespace()
    del namespace["name"]

    with pytest.raises(ToolRegistrationError, match="name"):
        type("MissingNameTool", (BaseTool,), namespace)


@pytest.mark.parametrize("name", ["Bad", "1bad", "bad-name", "bad name", ""])
def test_invalid_name_is_rejected(name: str) -> None:
    with pytest.raises(ToolRegistrationError, match="name"):
        type("InvalidNameTool", (BaseTool,), _tool_namespace(name=name))


@pytest.mark.parametrize("description", ["", "   "])
def test_blank_description_is_rejected(description: str) -> None:
    with pytest.raises(ToolRegistrationError, match="description"):
        type(
            "BlankDescriptionTool",
            (BaseTool,),
            _tool_namespace(description=description),
        )


@pytest.mark.parametrize("args_model", [dict, object, "SearchArgs"])
def test_args_model_must_be_a_pydantic_model(args_model: object) -> None:
    with pytest.raises(ToolRegistrationError, match="args_model"):
        type(
            "BadArgsTool",
            (BaseTool,),
            _tool_namespace(args_model=args_model),
        )


@pytest.mark.parametrize("permission", ["read", 1, None])
def test_permission_must_be_a_tool_permission(permission: object) -> None:
    with pytest.raises(ToolRegistrationError, match="permission"):
        type(
            "BadPermissionTool",
            (BaseTool,),
            _tool_namespace(permission=permission),
        )


@pytest.mark.parametrize("timeout", [0, -1, True, float("nan"), float("inf"), "5"])
def test_timeout_must_be_positive_and_finite(timeout: object) -> None:
    with pytest.raises(ToolRegistrationError, match="timeout_seconds"):
        type(
            "BadTimeoutTool",
            (BaseTool,),
            _tool_namespace(timeout_seconds=timeout),
        )


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "100"])
def test_max_output_chars_must_be_a_positive_integer(value: object) -> None:
    with pytest.raises(ToolRegistrationError, match="max_output_chars"):
        type(
            "BadOutputLimitTool",
            (BaseTool,),
            _tool_namespace(max_output_chars=value),
        )


def test_validate_accepts_valid_arguments() -> None:
    args = EchoTool().validate({"query": "find orders", "limit": 5, "mode": "hybrid"})

    assert isinstance(args, SearchArgs)
    assert args.query == "find orders"
    assert args.limit == 5
    assert args.mode == "hybrid"


def test_validate_applies_defaults() -> None:
    args = EchoTool().validate({"query": "find orders"})

    assert isinstance(args, SearchArgs)
    assert args.limit == 10
    assert args.mode == "keyword"


def test_missing_required_argument_is_rejected() -> None:
    with pytest.raises(ToolValidationError) as exc_info:
        EchoTool().validate({"limit": 5})

    assert exc_info.value.details["tool_name"] == "echo"
    locations = [error["location"] for error in exc_info.value.details["errors"]]
    assert ["query"] in locations


def test_wrong_argument_type_is_rejected() -> None:
    with pytest.raises(ToolValidationError) as exc_info:
        EchoTool().validate({"query": "find orders", "limit": "many"})

    locations = [error["location"] for error in exc_info.value.details["errors"]]
    assert ["limit"] in locations


def test_argument_range_is_enforced() -> None:
    with pytest.raises(ToolValidationError) as exc_info:
        EchoTool().validate({"query": "find orders", "limit": 0})

    locations = [error["location"] for error in exc_info.value.details["errors"]]
    assert ["limit"] in locations


def test_unknown_argument_is_rejected() -> None:
    with pytest.raises(ToolValidationError) as exc_info:
        EchoTool().validate({"query": "find orders", "unexpected": True})

    locations = [error["location"] for error in exc_info.value.details["errors"]]
    assert ["unexpected"] in locations


def test_non_mapping_arguments_are_rejected() -> None:
    with pytest.raises(ToolValidationError, match="must be a mapping") as exc_info:
        EchoTool().validate(["find orders"])  # type: ignore[arg-type]

    assert exc_info.value.details == {"tool_name": "echo"}


def test_validation_error_does_not_leak_raw_input() -> None:
    secret = "sk-do-not-leak-this-value"

    with pytest.raises(ToolValidationError) as exc_info:
        EchoTool().validate({"query": "find orders", "limit": "not-a-number", "extra": secret})

    assert secret not in exc_info.value.message
    assert secret not in str(exc_info.value.details)


def test_validation_error_has_stable_code() -> None:
    with pytest.raises(ToolValidationError) as exc_info:
        EchoTool().validate({})

    assert exc_info.value.code == "tool_validation_error"
    assert isinstance(exc_info.value, InvalidInputError)


def test_json_schema_has_openai_function_shape() -> None:
    schema = EchoTool.json_schema()

    assert set(schema) == {"type", "function"}
    assert schema["type"] == "function"
    function = schema["function"]
    assert isinstance(function, dict)
    assert set(function) == {"name", "description", "parameters"}
    assert function["name"] == "echo"
    assert function["description"] == EchoTool.description


def test_json_schema_parameters_reflect_the_argument_model() -> None:
    parameters = _parameters()

    assert parameters["type"] == "object"
    assert "title" not in parameters
    assert parameters["additionalProperties"] is False
    assert parameters["required"] == ["query"]
    properties = parameters["properties"]
    assert isinstance(properties, dict)
    assert set(properties) == {"query", "limit", "mode"}


def test_json_schema_exports_descriptions_enums_and_bounds() -> None:
    properties = _parameters()["properties"]
    assert isinstance(properties, dict)

    query = properties["query"]
    assert isinstance(query, dict)
    assert query["type"] == "string"
    assert query["minLength"] == 1
    assert query["description"] == "Search query"

    limit = properties["limit"]
    assert isinstance(limit, dict)
    assert limit["type"] == "integer"
    assert limit["minimum"] == 1
    assert limit["maximum"] == 50
    assert limit["default"] == 10
    assert limit["description"] == "Maximum results"

    mode = properties["mode"]
    assert isinstance(mode, dict)
    assert mode["enum"] == ["keyword", "hybrid"]
    assert mode["default"] == "keyword"
    assert mode["description"] == "Retrieval mode"


def test_json_schema_nested_model_uses_defs() -> None:
    parameters = NestedTool.json_schema()["function"]["parameters"]
    assert isinstance(parameters, dict)

    definitions = parameters["$defs"]
    assert isinstance(definitions, dict)
    assert "NestedOptions" in definitions

    properties = parameters["properties"]
    assert isinstance(properties, dict)
    options = properties["options"]
    assert isinstance(options, dict)
    assert options["$ref"] == "#/$defs/NestedOptions"


def test_json_schema_is_consistent_between_class_and_instance() -> None:
    assert EchoTool.json_schema() == EchoTool().json_schema()


def test_json_schema_is_json_serializable() -> None:
    serialized = json.dumps(EchoTool.json_schema())

    assert '"type": "function"' in serialized


def test_tool_instances_reject_state_assignment() -> None:
    tool = EchoTool()

    with pytest.raises(AttributeError, match="stateless"):
        tool.session = object()  # type: ignore[attr-defined]


def test_run_does_not_retain_service_or_result() -> None:
    tool = EchoTool()
    args = tool.validate({"query": "find orders"})
    service = object()

    output = tool.run(args, service)  # type: ignore[arg-type]

    assert output == {"query": "find orders", "limit": 10, "mode": "keyword"}
    assert not hasattr(tool, "service")
    assert not hasattr(tool, "result")


def test_tool_validation_error_extends_invalid_input() -> None:
    error = ToolValidationError("bad arguments")

    assert isinstance(error, InvalidInputError)
    assert error.code == "tool_validation_error"
    assert error.http_status == 400
    assert error.category is ErrorCategory.VALIDATION


def test_tool_permission_error_extends_permission_denied() -> None:
    error = ToolPermissionDeniedError("not allowed")

    assert isinstance(error, PermissionDeniedError)
    assert error.code == "tool_permission_denied"
    assert error.http_status == 403
    assert error.category is ErrorCategory.PERMISSION


def test_tool_registration_error_belongs_to_tool_family() -> None:
    error = ToolRegistrationError("bad definition")

    assert isinstance(error, ToolError)
    assert error.code == "tool_registration_error"
    assert error.category is ErrorCategory.TOOL
