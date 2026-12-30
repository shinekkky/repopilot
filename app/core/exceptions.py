"""RepoPilot error hierarchy with stable API error metadata."""

from __future__ import annotations

from typing import Any

from app.core.constants import ErrorCategory


class RepoPilotError(Exception):
    """Base class for expected application errors.

    Subclasses define stable codes, HTTP status codes, and default retryability.
    Unexpected exceptions must not be converted into this type silently.
    """

    code = "internal_error"
    category = ErrorCategory.INTERNAL
    http_status = 500
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.code
        self.details = details or {}
        self.retryable = self.retryable if retryable is None else retryable

    def to_dict(self, *, request_id: str | None = None) -> dict[str, Any]:
        """Convert the error into a serializable response payload."""

        from app.core.logging import redact_sensitive_data

        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "category": self.category.value,
            "retryable": self.retryable,
            "details": redact_sensitive_data(self.details),
        }
        if request_id:
            payload["request_id"] = request_id
        return payload

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class ConfigurationError(RepoPilotError):
    """Invalid or unusable process configuration."""

    code = "configuration_error"
    category = ErrorCategory.CONFIGURATION


class InvalidInputError(RepoPilotError):
    """A request or tool argument failed semantic validation."""

    code = "invalid_input"
    category = ErrorCategory.VALIDATION
    http_status = 400


class NotFoundError(RepoPilotError):
    """A requested resource does not exist."""

    code = "not_found"
    category = ErrorCategory.NOT_FOUND
    http_status = 404


class PermissionDeniedError(RepoPilotError):
    """The caller or agent lacks permission for an operation."""

    code = "permission_denied"
    category = ErrorCategory.PERMISSION
    http_status = 403


class AuthenticationError(RepoPilotError):
    """Authentication is missing or invalid."""

    code = "authentication_error"
    category = ErrorCategory.AUTHENTICATION
    http_status = 401


class ConflictError(RepoPilotError):
    """The operation conflicts with current resource state."""

    code = "conflict"
    category = ErrorCategory.CONFLICT
    http_status = 409


class DependencyUnavailableError(RepoPilotError):
    """A required external dependency is unavailable."""

    code = "dependency_unavailable"
    category = ErrorCategory.DEPENDENCY
    http_status = 503
    retryable = True


class RepositoryAccessError(RepoPilotError):
    """A repository path is missing, unsafe, or inaccessible."""

    code = "repository_access_error"
    category = ErrorCategory.REPOSITORY
    http_status = 400


class RepositoryIndexError(RepoPilotError):
    """Repository indexing failed."""

    code = "repository_index_error"
    category = ErrorCategory.REPOSITORY


class ToolError(RepoPilotError):
    """A tool failed during execution."""

    code = "tool_error"
    category = ErrorCategory.TOOL


class ToolNotFoundError(RepoPilotError):
    """A requested tool is not registered."""

    code = "tool_not_found"
    category = ErrorCategory.TOOL
    http_status = 404


class ToolTimeoutError(ToolError):
    """A tool exceeded its execution deadline."""

    code = "tool_timeout"
    http_status = 504
    retryable = True


class ToolValidationError(InvalidInputError):
    """Tool arguments failed schema or semantic validation."""

    code = "tool_validation_error"


class ToolPermissionDeniedError(PermissionDeniedError):
    """The caller lacks permission to execute a tool."""

    code = "tool_permission_denied"


class ToolExecutionError(ToolError):
    """A tool raised an unexpected error during execution."""

    code = "tool_execution_error"


class ToolOutputTooLargeError(ToolError):
    """A tool produced output above the configured size limit."""

    code = "tool_output_too_large"


class ToolRegistrationError(ToolError):
    """A tool definition is invalid or conflicts with the registry."""

    code = "tool_registration_error"


class PatchConflictError(RepoPilotError):
    """A patch no longer applies to the current file state."""

    code = "patch_conflict"
    category = ErrorCategory.CONFLICT
    http_status = 409
    retryable = True


class LLMServiceError(RepoPilotError):
    """An LLM request failed."""

    code = "llm_service_error"
    category = ErrorCategory.LLM
    http_status = 502
    retryable = True


class AgentError(RepoPilotError):
    """An agent runtime, planning, or state invariant failed."""

    code = "agent_error"
    category = ErrorCategory.AGENT


class AgentStateError(AgentError):
    """An agent attempted an illegal state transition."""

    code = "agent_state_error"
    http_status = 409


class AgentPlanningError(AgentError):
    """A planner produced an invalid, unparseable, or unsafe action."""

    code = "agent_planning_error"
    http_status = 502
    retryable = True


class AgentTaskNotFoundError(NotFoundError):
    """A submitted agent task is not present in the in-process task store."""

    code = "agent_task_not_found"
    category = ErrorCategory.AGENT
    http_status = 404


class AgentProviderUnavailableError(AgentError):
    """The model provider required by a planner is unavailable."""

    code = "agent_provider_unavailable"
    http_status = 503
    retryable = True


class SandboxViolationError(RepoPilotError):
    """An operation was rejected by sandbox policy."""

    code = "sandbox_violation"
    category = ErrorCategory.SANDBOX
    http_status = 403


class WorkspaceError(RepoPilotError):
    """A workspace operation failed."""

    code = "workspace_error"
    category = ErrorCategory.WORKSPACE


class WorkspaceNotFoundError(NotFoundError):
    """A workspace ID is not present in the store."""

    code = "workspace_not_found"
    category = ErrorCategory.WORKSPACE


class WorkspacePathError(WorkspaceError):
    """A workspace path is invalid, absolute, or escapes the workspace root."""

    code = "workspace_path_error"
    http_status = 400


class WorkspaceLimitError(WorkspaceError):
    """A workspace exceeded a file-count, file-size, or total-size limit."""

    code = "workspace_limit_error"
    http_status = 400


class WorkspaceFileNotFoundError(NotFoundError):
    """A workspace file does not exist."""

    code = "workspace_file_not_found"
    category = ErrorCategory.WORKSPACE


class WorkspaceFileError(WorkspaceError):
    """A workspace file was rejected as sensitive, binary, or unsupported."""

    code = "workspace_file_error"
    http_status = 400


class PatchError(RepoPilotError):
    """A patch operation failed."""

    code = "patch_error"
    category = ErrorCategory.PATCH


class PatchNotFoundError(NotFoundError):
    """A patch ID is not present in the store."""

    code = "patch_not_found"
    category = ErrorCategory.PATCH


class PatchValidationError(PatchError):
    """A patch is malformed or fails its preconditions."""

    code = "patch_validation_error"
    http_status = 400


class PatchStateError(PatchError):
    """A patch operation is illegal in the patch's current state."""

    code = "patch_state_error"
    http_status = 409


class PatchApprovalRequiredError(PatchError):
    """A patch cannot be applied before explicit user approval."""

    code = "patch_approval_required"
    http_status = 409


class PatchApplyError(PatchError):
    """A patch apply or rollback restore failed at the filesystem level."""

    code = "patch_apply_error"
    http_status = 500


class TestingError(RepoPilotError):
    """A test discovery or execution operation failed."""

    code = "testing_error"
    category = ErrorCategory.TESTING


class TestDiscoveryError(TestingError):
    """Test discovery could not complete."""

    code = "test_discovery_error"
    http_status = 400


class TestRunNotFoundError(NotFoundError):
    """A test run ID is not present in the store."""

    code = "test_run_not_found"
    category = ErrorCategory.TESTING


class TestExecutionError(TestingError):
    """A test run failed to execute."""

    code = "test_execution_error"
    http_status = 500


class TestExecutionDisabledError(TestingError):
    """Test execution is disabled by policy or configuration."""

    code = "test_execution_disabled"
    http_status = 403


class SandboxUnavailableError(TestingError):
    """No safe container runtime is available for test execution."""

    code = "sandbox_unavailable"
    http_status = 503
    retryable = True


class TestRunStateError(TestingError):
    """An operation is illegal in the test run's current state."""

    code = "test_run_state_error"
    http_status = 409


class RecoveryStateError(TestingError):
    """A recovery-loop operation is illegal in the session's current state."""

    code = "recovery_state_error"
    http_status = 409


class EvaluationError(RepoPilotError):
    """Benchmark or evaluation execution failed."""

    code = "evaluation_error"
    category = ErrorCategory.EVALUATION


class ServiceUnavailableError(RepoPilotError):
    """The service cannot currently satisfy a request."""

    code = "service_unavailable"
    category = ErrorCategory.DEPENDENCY
    http_status = 503
    retryable = True
