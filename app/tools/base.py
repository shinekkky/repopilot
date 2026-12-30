"""Base contract for RepoPilot tools.

Tools are stateless class-level definitions. Execution dependencies such as a
``RepositoryService`` are passed to :meth:`BaseTool.run` for each call; a tool
instance must never store a session, service, request context, or result.
"""

from __future__ import annotations

import math
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar

from pydantic import BaseModel, ValidationError

from app.core.exceptions import ToolRegistrationError, ToolValidationError

if TYPE_CHECKING:
    from app.services.repository_service import RepositoryService


_TOOL_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


class ToolPermission(StrEnum):
    """Capabilities a tool may require.

    ``READ`` tools only read repository state. ``WRITE`` and ``EXECUTE`` are
    defined so that tool authors can declare them, but the current policy
    rejects them by default: no write or execution capability is opened in this
    phase. Adding a permission does not, by itself, grant it.
    """

    READ = "read"
    WRITE = "write"
    EXECUTE = "execute"


def _validate_tool_definition(tool_type: type[object]) -> None:
    """Validate class-level tool metadata at definition time."""

    class_name = tool_type.__name__

    name = getattr(tool_type, "name", None)
    if not isinstance(name, str) or not name:
        raise ToolRegistrationError(
            "Tool class must define a non-empty 'name'",
            details={"tool_class": class_name},
        )
    if not _TOOL_NAME_PATTERN.fullmatch(name):
        raise ToolRegistrationError(
            "Tool 'name' must match ^[a-z][a-z0-9_]*$",
            details={"tool_class": class_name, "name": name},
        )

    description = getattr(tool_type, "description", None)
    if not isinstance(description, str) or not description.strip():
        raise ToolRegistrationError(
            "Tool class must define a non-empty 'description'",
            details={"tool_class": class_name, "name": name},
        )

    args_model = getattr(tool_type, "args_model", None)
    if not isinstance(args_model, type) or not issubclass(args_model, BaseModel):
        raise ToolRegistrationError(
            "Tool 'args_model' must be a Pydantic BaseModel subclass",
            details={"tool_class": class_name, "name": name},
        )

    permission = getattr(tool_type, "permission", None)
    if not isinstance(permission, ToolPermission):
        raise ToolRegistrationError(
            "Tool 'permission' must be a ToolPermission value",
            details={"tool_class": class_name, "name": name},
        )

    timeout_seconds = getattr(tool_type, "timeout_seconds", None)
    if timeout_seconds is not None:
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int | float):
            raise ToolRegistrationError(
                "Tool 'timeout_seconds' must be a positive number or None",
                details={"tool_class": class_name, "name": name},
            )
        if not math.isfinite(float(timeout_seconds)) or float(timeout_seconds) <= 0:
            raise ToolRegistrationError(
                "Tool 'timeout_seconds' must be a positive finite number",
                details={"tool_class": class_name, "name": name},
            )

    max_output_chars = getattr(tool_type, "max_output_chars", None)
    if max_output_chars is not None and (
        isinstance(max_output_chars, bool)
        or not isinstance(max_output_chars, int)
        or max_output_chars <= 0
    ):
        raise ToolRegistrationError(
            "Tool 'max_output_chars' must be a positive integer or None",
            details={"tool_class": class_name, "name": name},
        )


class BaseTool(ABC):
    """Stateless base class for callable RepoPilot tools."""

    name: ClassVar[str]
    description: ClassVar[str]
    args_model: ClassVar[type[BaseModel]]

    permission: ClassVar[ToolPermission] = ToolPermission.READ
    #: Which service the executor injects into :meth:`run`. Repository tools use
    #: ``RepositoryService`` (the default); workspace and patch tools declare
    #: their own service so the executor can construct the correct one.
    service_kind: ClassVar[str] = "repository"
    timeout_seconds: ClassVar[float | None] = None
    # ``None`` inherits the global ``settings.tool_max_output_chars`` limit; a
    # positive integer overrides it for this tool. Zero/negative are rejected.
    max_output_chars: ClassVar[int | None] = None

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        _validate_tool_definition(cls)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(
            "Tool instances are stateless; pass request and execution state to "
            "run() instead of storing it on the tool instance"
        )

    @classmethod
    def json_schema(cls) -> dict[str, object]:
        """Export an OpenAI function-calling schema from ``args_model``.

        The schema is generated by Pydantic; no separate hand-maintained schema
        is allowed. The top-level Pydantic ``title`` is removed because it is
        not part of the function definition, while nested ``$defs`` and
        ``$ref`` values required by complex models are preserved.
        """

        _validate_tool_definition(cls)
        parameters = cls.args_model.model_json_schema()
        parameters.pop("title", None)
        return {
            "type": "function",
            "function": {
                "name": cls.name,
                "description": cls.description,
                "parameters": parameters,
            },
        }

    def validate(self, raw_args: Mapping[str, object]) -> BaseModel:
        """Validate raw arguments with the tool's Pydantic argument model.

        Validation details intentionally omit the raw input values so secrets
        and file contents cannot leak through error payloads or logs.
        """

        if not isinstance(raw_args, Mapping):
            raise ToolValidationError(
                f"Arguments for tool '{self.name}' must be a mapping",
                details={"tool_name": self.name},
            )

        try:
            return self.args_model.model_validate(dict(raw_args))
        except ValidationError as exc:
            errors = [
                {
                    "location": list(error.get("loc", ())),
                    "message": error.get("msg", "Invalid value"),
                    "type": error.get("type", "value_error"),
                }
                for error in exc.errors(
                    include_input=False,
                    include_url=False,
                    include_context=False,
                )
            ]
            raise ToolValidationError(
                f"Invalid arguments for tool '{self.name}'",
                details={"tool_name": self.name, "errors": errors},
            ) from exc

    @abstractmethod
    def run(self, args: BaseModel, service: RepositoryService) -> object:
        """Execute the tool with validated arguments and a scoped service.

        ``service`` is provided by the caller for each execution. Implementations
        must not retain it or any other request-scoped object.
        """
