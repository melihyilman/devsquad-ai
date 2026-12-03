"""FastAPI application factory with lifespan management, CORS, and domain exception handlers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.deps import AppContainer
from app.api.routes import router
from app.config import Settings, get_settings
from app.domain.errors import (
    ApprovalRequiredError,
    DevSquadError,
    PathConfinementError,
    PolicyViolationError,
)
from app.execution.artifacts import ArtifactStore
from app.execution.workspace import WorkspaceManager
from app.integrations.llm_factory import LLMFactory, ScriptedRoleCallback
from app.observability.logging import configure_logging
from app.orchestration.graph import DevSquadOrchestrator
from app.persistence.db import DatabaseManager
from app.retrieval.service import CodeRetrievalService
from app.workers.bus import RunEventBus
from app.workers.runner import BackgroundJobDispatcher


def create_app(
    settings_override: Settings | None = None,
    *,
    scripted_handler: ScriptedRoleCallback | None = None,
) -> FastAPI:
    """Create and configure the DevSquad AI FastAPI application."""
    settings = settings_override or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        redactor = configure_logging(settings)
        db = DatabaseManager(settings.database_url)
        if settings.database_url.startswith("sqlite"):
            await db.create_all()

        retrieval = CodeRetrievalService(settings)
        workspace_mgr = WorkspaceManager(settings)
        artifact_store = ArtifactStore(settings, redactor)
        event_bus = RunEventBus(settings)
        effective_scripted = scripted_handler
        if effective_scripted is None and settings.llm_provider == "fake_scripted":
            from app.integrations.scripted_fixtures import build_default_scripted_demo_handler

            effective_scripted = build_default_scripted_demo_handler()

        llm_factory = LLMFactory(settings, scripted_handler=effective_scripted)
        orchestrator = DevSquadOrchestrator(
            settings=settings,
            db=db,
            retrieval_service=retrieval,
            llm_factory=llm_factory,
            broadcaster=event_bus.publish_event,
            cancel_checker=event_bus.is_cancelled,
        )
        dispatcher = BackgroundJobDispatcher(
            settings=settings,
            db=db,
            retrieval=retrieval,
            orchestrator=orchestrator,
            event_bus=event_bus,
        )
        app.state.container = AppContainer(
            settings=settings,
            redactor=redactor,
            db=db,
            retrieval=retrieval,
            workspace_manager=workspace_mgr,
            artifact_store=artifact_store,
            event_bus=event_bus,
            orchestrator=orchestrator,
            dispatcher=dispatcher,
        )
        yield
        await dispatcher.close()
        await event_bus.close()
        await retrieval.close()
        await db.dispose()

    app = FastAPI(
        title="DevSquad AI API",
        version="0.1.0",
        description=(
            "Stateful multi-agent software engineering platform with LangGraph, "
            "Code RAG (Qdrant), sandboxed tool calling, and human-approved GitHub PRs."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(PathConfinementError)
    async def _handle_confinement(_: Request, exc: PathConfinementError) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"error": {"code": exc.code, "message": str(exc)}},
        )

    @app.exception_handler(ApprovalRequiredError)
    async def _handle_approval(_: Request, exc: ApprovalRequiredError) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"error": {"code": exc.code, "message": str(exc)}},
        )

    @app.exception_handler(PolicyViolationError)
    async def _handle_policy(_: Request, exc: PolicyViolationError) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"error": {"code": exc.code, "message": str(exc)}},
        )

    @app.exception_handler(DevSquadError)
    async def _handle_domain(_: Request, exc: DevSquadError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"error": {"code": exc.code, "message": str(exc)}},
        )

    app.include_router(router)
    return app


app = create_app()
