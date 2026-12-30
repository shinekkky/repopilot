"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.agent.service import AgentService
from app.api.error_handlers import register_exception_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.routes.agent import router as agent_router
from app.api.routes.health import router as health_router
from app.api.routes.patch import router as patch_router
from app.api.routes.repositories import router as repository_router
from app.api.routes.testing import router as testing_router
from app.api.routes.workspace import router as workspace_router
from app.core.config import Settings, get_settings
from app.core.constants import APP_DESCRIPTION
from app.core.database import DatabaseManager
from app.core.logging import configure_logging, get_logger
from app.tools.factory import build_agent_tool_registry
from app.tools.registry import ToolRegistry
from app.tools.repository import build_repository_tool_registry

logger = get_logger("repopilot.app")


def create_app(
    settings: Settings | None = None,
    registry: ToolRegistry | None = None,
) -> FastAPI:
    """Build a FastAPI application with isolated settings and database state."""

    resolved_settings = settings or get_settings()
    configure_logging(
        level=resolved_settings.log_level,
        log_format=resolved_settings.log_format,
    )

    database = DatabaseManager(resolved_settings)
    tool_registry = registry if registry is not None else build_repository_tool_registry()
    tool_registry.freeze()
    agent_tool_registry = build_agent_tool_registry()
    agent_tool_registry.freeze()
    agent_service = AgentService(agent_tool_registry, database, resolved_settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        database.initialize()
        logger.info(
            "application.started",
            extra={"data": resolved_settings.safe_summary()},
        )
        try:
            yield
        finally:
            database.dispose()
            logger.info("application.stopped")

    application = FastAPI(
        title=resolved_settings.app_name,
        version=__version__,
        description=APP_DESCRIPTION,
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.db = database
    application.state.tool_registry = tool_registry
    application.state.agent_service = agent_service

    application.add_middleware(RequestContextMiddleware)
    application.include_router(health_router, prefix=resolved_settings.api_prefix)
    application.include_router(repository_router, prefix=resolved_settings.api_prefix)
    application.include_router(agent_router, prefix=resolved_settings.api_prefix)
    application.include_router(workspace_router, prefix=resolved_settings.api_prefix)
    application.include_router(patch_router, prefix=resolved_settings.api_prefix)
    application.include_router(testing_router, prefix=resolved_settings.api_prefix)
    register_exception_handlers(application)
    return application


app = create_app()
