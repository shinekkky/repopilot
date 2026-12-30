"""Agent task submission and trace retrieval routes."""

from __future__ import annotations

from fastapi import APIRouter, Request, status

from app.agent.models import AgentExecutionResult, AgentExecutionTrace
from app.agent.service import AgentService
from app.api.schemas.agent import AgentTaskRequest
from app.core.exceptions import ConfigurationError

router = APIRouter(prefix="/agent", tags=["agent"])


def get_agent_service(request: Request) -> AgentService:
    """Return the in-process agent service bound to the application."""

    service = getattr(request.app.state, "agent_service", None)
    if not isinstance(service, AgentService):
        raise ConfigurationError("Application agent service is not initialized")
    return service


@router.post(
    "/tasks",
    response_model=AgentExecutionResult,
    status_code=status.HTTP_200_OK,
    summary="Submit an agent task and run it in-process",
    description=(
        "Runs the task synchronously and returns its summary result. Tasks are "
        "stored in memory only and do not survive a process restart."
    ),
)
def submit_agent_task(payload: AgentTaskRequest, request: Request) -> AgentExecutionResult:
    """Submit and execute one repository analysis task."""

    return get_agent_service(request).submit(payload.task, repository_id=payload.repository_id)


@router.get(
    "/tasks/{task_id}",
    response_model=AgentExecutionResult,
    summary="Get an agent task result",
)
def get_agent_task(task_id: str, request: Request) -> AgentExecutionResult:
    """Return the stored summary result for a previously submitted task."""

    return get_agent_service(request).get(task_id)


@router.get(
    "/tasks/{task_id}/trace",
    response_model=AgentExecutionTrace,
    summary="Get an agent task execution trace",
)
def get_agent_trace(task_id: str, request: Request) -> AgentExecutionTrace:
    """Return the full step-by-step execution trace for a task."""

    return get_agent_service(request).get_trace(task_id)
