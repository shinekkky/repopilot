"""Unit tests for the ToolRegistry container."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from app.core.exceptions import ToolError, ToolNotFoundError, ToolRegistrationError
from app.tools.base import BaseTool
from app.tools.registry import ToolRegistry
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService


pytestmark = pytest.mark.unit


class ProbeArgs(BaseModel):
    """Argument model for registry probe tools."""

    query: str = Field(min_length=1, description="Probe query")


class ProbeTool(BaseTool):
    """Minimal tool used to exercise registry behaviour."""

    name = "probe"
    description = "Registry probe tool for unit tests."
    args_model = ProbeArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise NotImplementedError


class AlphaTool(BaseTool):
    """Second tool whose name sorts before ``probe``."""

    name = "alpha_tool"
    description = "Registry ordering probe tool."
    args_model = ProbeArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise NotImplementedError


class ZetaTool(BaseTool):
    """Third tool whose name sorts after ``probe``."""

    name = "zeta_tool"
    description = "Registry ordering probe tool."
    args_model = ProbeArgs

    def run(self, args: BaseModel, service: RepositoryService) -> object:
        raise NotImplementedError


def _function_name(schema: dict[str, object]) -> object:
    function = schema["function"]
    assert isinstance(function, dict)
    return function["name"]


# ---------------------------------------------------------------------------
# 8.1 Initialization
# ---------------------------------------------------------------------------


def test_empty_registry_can_be_created() -> None:
    registry = ToolRegistry()

    assert registry.is_frozen is False
    assert registry.list_tools() == []
    assert registry.export_tool_schemas() == []
    assert registry.has_tool("probe") is False


# ---------------------------------------------------------------------------
# 8.2 Registration
# ---------------------------------------------------------------------------


def test_register_valid_tool_succeeds() -> None:
    registry = ToolRegistry()
    tool = ProbeTool()

    registry.register(tool)

    assert registry.has_tool("probe") is True
    assert registry.get("probe") is tool


def test_register_multiple_tools_with_different_names_succeeds() -> None:
    registry = ToolRegistry()

    registry.register(ProbeTool())
    registry.register(AlphaTool())

    assert registry.has_tool("probe") is True
    assert registry.has_tool("alpha_tool") is True


@pytest.mark.parametrize("candidate", [object(), "probe", 42, ProbeTool])
def test_register_rejects_non_base_tool_objects(candidate: object) -> None:
    registry = ToolRegistry()

    with pytest.raises(ToolRegistrationError, match="BaseTool instances") as exc_info:
        registry.register(candidate)  # type: ignore[arg-type]

    assert exc_info.value.details == {"tool_type": type(candidate).__name__}


def test_register_base_tool_class_itself_is_rejected() -> None:
    registry = ToolRegistry()

    with pytest.raises(ToolRegistrationError, match="BaseTool instances"):
        registry.register(ProbeTool)  # type: ignore[arg-type]


def test_duplicate_registration_is_rejected_by_default() -> None:
    registry = ToolRegistry()
    first = ProbeTool()
    second = ProbeTool()
    registry.register(first)

    with pytest.raises(ToolRegistrationError, match="already registered") as exc_info:
        registry.register(second)

    assert exc_info.value.details == {"tool_name": "probe"}
    assert registry.get("probe") is first


def test_replace_flag_replaces_existing_tool() -> None:
    registry = ToolRegistry()
    first = ProbeTool()
    second = ProbeTool()
    registry.register(first)

    registry.register(second, replace=True)

    assert registry.get("probe") is second
    assert registry.get("probe") is not first


def test_replace_flag_allows_registering_when_name_is_absent() -> None:
    registry = ToolRegistry()

    registry.register(ProbeTool(), replace=True)

    assert registry.has_tool("probe") is True


def test_invalid_tool_cannot_enter_through_replace() -> None:
    registry = ToolRegistry()
    original = ProbeTool()
    registry.register(original)

    with pytest.raises(ToolRegistrationError, match="BaseTool instances"):
        registry.register(object(), replace=True)  # type: ignore[arg-type]

    assert registry.get("probe") is original


# ---------------------------------------------------------------------------
# 8.3 Lookup
# ---------------------------------------------------------------------------


def test_get_unknown_tool_raises_tool_not_found() -> None:
    registry = ToolRegistry()

    with pytest.raises(ToolNotFoundError) as exc_info:
        registry.get("missing")

    assert exc_info.value.code == "tool_not_found"
    assert exc_info.value.details == {"tool_name": "missing"}


def test_has_tool_returns_false_for_unknown_names() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())

    assert registry.has_tool("missing") is False
    assert registry.has_tool("") is False


def test_name_lookup_is_exact_and_case_sensitive() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())

    assert registry.has_tool("probe") is True
    assert registry.has_tool("Probe") is False
    assert registry.has_tool("PROBE") is False
    assert registry.has_tool("probe_extra") is False

    with pytest.raises(ToolNotFoundError):
        registry.get("Probe")


def test_list_tools_is_sorted_by_name() -> None:
    registry = ToolRegistry()
    registry.register(ZetaTool())
    registry.register(ProbeTool())
    registry.register(AlphaTool())

    names = [tool.name for tool in registry.list_tools()]

    assert names == ["alpha_tool", "probe", "zeta_tool"]


def test_list_tools_returns_a_new_list() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())

    returned = registry.list_tools()
    returned.clear()

    assert registry.has_tool("probe") is True
    assert len(registry.list_tools()) == 1


def test_list_tools_mutations_cannot_inject_tools() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())

    returned = registry.list_tools()
    returned.append(AlphaTool())

    assert registry.has_tool("alpha_tool") is False


# ---------------------------------------------------------------------------
# 8.4 Schema export
# ---------------------------------------------------------------------------


def test_export_single_tool_schema_matches_base_tool_schema() -> None:
    registry = ToolRegistry()
    tool = ProbeTool()
    registry.register(tool)

    schemas = registry.export_tool_schemas()

    assert schemas == [tool.json_schema()]
    assert _function_name(schemas[0]) == "probe"


def test_export_tool_schemas_are_sorted_by_name() -> None:
    registry = ToolRegistry()
    registry.register(ZetaTool())
    registry.register(ProbeTool())
    registry.register(AlphaTool())

    schemas = registry.export_tool_schemas()

    assert [_function_name(schema) for schema in schemas] == [
        "alpha_tool",
        "probe",
        "zeta_tool",
    ]


def test_exported_schemas_are_json_serializable() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())
    registry.register(AlphaTool())

    serialized = json.dumps(registry.export_tool_schemas())

    assert '"name": "alpha_tool"' in serialized
    assert '"name": "probe"' in serialized


def test_schema_mutations_do_not_affect_the_registry() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())

    schemas = registry.export_tool_schemas()
    function = schemas[0]["function"]
    assert isinstance(function, dict)
    function["name"] = "hijacked"

    assert _function_name(registry.export_tool_schemas()[0]) == "probe"


def test_empty_registry_exports_no_schemas() -> None:
    registry = ToolRegistry()

    assert registry.export_tool_schemas() == []


# ---------------------------------------------------------------------------
# 8.5 Freeze
# ---------------------------------------------------------------------------


def test_freeze_sets_frozen_state() -> None:
    registry = ToolRegistry()

    assert registry.is_frozen is False
    registry.freeze()

    assert registry.is_frozen is True


def test_freeze_is_idempotent() -> None:
    registry = ToolRegistry()
    registry.freeze()

    registry.freeze()

    assert registry.is_frozen is True


def test_frozen_registry_rejects_registration() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())
    registry.freeze()

    with pytest.raises(ToolRegistrationError, match="frozen") as exc_info:
        registry.register(AlphaTool())

    assert exc_info.value.details == {"tool_name": "alpha_tool", "replace": False}
    assert registry.has_tool("alpha_tool") is False


def test_frozen_registry_rejects_replace_registration() -> None:
    registry = ToolRegistry()
    original = ProbeTool()
    registry.register(original)
    registry.freeze()

    with pytest.raises(ToolRegistrationError, match="frozen") as exc_info:
        registry.register(ProbeTool(), replace=True)

    assert exc_info.value.details == {"tool_name": "probe", "replace": True}
    assert registry.get("probe") is original


def test_frozen_registry_rejects_registration_of_invalid_objects() -> None:
    registry = ToolRegistry()
    registry.freeze()

    with pytest.raises(ToolRegistrationError, match="frozen"):
        registry.register(object())  # type: ignore[arg-type]


def test_frozen_registry_still_supports_queries() -> None:
    registry = ToolRegistry()
    tool = ProbeTool()
    registry.register(tool)
    registry.freeze()

    assert registry.get("probe") is tool
    assert registry.has_tool("probe") is True
    assert [item.name for item in registry.list_tools()] == ["probe"]
    assert registry.export_tool_schemas() == [tool.json_schema()]


def test_frozen_state_cannot_be_mutated_through_public_api() -> None:
    registry = ToolRegistry()
    registry.freeze()

    with pytest.raises(AttributeError):
        registry.is_frozen = False  # type: ignore[misc]

    assert registry.is_frozen is True


def test_registry_does_not_expose_internal_containers() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())

    assert not hasattr(registry, "tools")
    assert not hasattr(registry, "_frozen_registry")


# ---------------------------------------------------------------------------
# 8.6 Exception contract
# ---------------------------------------------------------------------------


def test_registration_error_belongs_to_existing_tool_family() -> None:
    error = ToolRegistrationError("bad")

    assert isinstance(error, ToolError)
    assert error.code == "tool_registration_error"
    assert error.category.value == "tool"


def test_not_found_error_keeps_stable_code() -> None:
    error = ToolNotFoundError("missing")

    assert error.code == "tool_not_found"
    assert error.http_status == 404


def test_registry_errors_do_not_expose_internal_stacks() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())
    registry.freeze()

    with pytest.raises(ToolRegistrationError) as registration_error:
        registry.register(ProbeTool())
    with pytest.raises(ToolNotFoundError) as lookup_error:
        registry.get("missing")

    assert "Traceback" not in str(registration_error.value)
    assert "Traceback" not in str(lookup_error.value)


# ---------------------------------------------------------------------------
# 8.7 Unregister
# ---------------------------------------------------------------------------


def test_unregister_removes_the_tool() -> None:
    registry = ToolRegistry()
    tool = ProbeTool()
    registry.register(tool)

    removed = registry.unregister("probe")

    assert removed is tool
    assert registry.has_tool("probe") is False


def test_unregister_unknown_tool_raises_not_found() -> None:
    registry = ToolRegistry()

    with pytest.raises(ToolNotFoundError) as exc_info:
        registry.unregister("missing")

    assert exc_info.value.details == {"tool_name": "missing"}


def test_unregister_is_rejected_when_frozen() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())
    registry.freeze()

    with pytest.raises(ToolRegistrationError, match="frozen"):
        registry.unregister("probe")

    assert registry.has_tool("probe") is True


# ---------------------------------------------------------------------------
# 8.8 Argument validation
# ---------------------------------------------------------------------------


def test_validate_arguments_delegates_to_the_tool() -> None:
    registry = ToolRegistry()
    registry.register(ProbeTool())

    validated = registry.validate_arguments("probe", {"query": "find orders"})

    assert isinstance(validated, ProbeArgs)
    assert validated.query == "find orders"


def test_validate_arguments_rejects_invalid_payload() -> None:
    from app.core.exceptions import ToolValidationError

    registry = ToolRegistry()
    registry.register(ProbeTool())

    with pytest.raises(ToolValidationError):
        registry.validate_arguments("probe", {"query": ""})


def test_validate_arguments_unknown_tool_raises_not_found() -> None:
    registry = ToolRegistry()

    with pytest.raises(ToolNotFoundError):
        registry.validate_arguments("missing", {"query": "x"})
