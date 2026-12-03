"""FastAPI service container and authentication/ownership dependencies."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from app.config import Settings
from app.execution.artifacts import ArtifactStore
from app.execution.workspace import WorkspaceManager
from app.observability.redaction import SecretRedactor
from app.orchestration.graph import DevSquadOrchestrator
from app.persistence.db import DatabaseManager
from app.retrieval.service import CodeRetrievalService
from app.workers.bus import RunEventBus
from app.workers.runner import BackgroundJobDispatcher


@dataclass
class AppContainer:
    """Application-scoped dependency container initialized during FastAPI lifespan."""

    settings: Settings
    redactor: SecretRedactor
    db: DatabaseManager
    retrieval: CodeRetrievalService
    workspace_manager: WorkspaceManager
    artifact_store: ArtifactStore
    event_bus: RunEventBus
    orchestrator: DevSquadOrchestrator
    dispatcher: BackgroundJobDispatcher


def get_container(request: Request) -> AppContainer:
    return request.app.state.container  # type: ignore[no-any-return]


async def get_operator_id(
    container: Annotated[AppContainer, Depends(get_container)],
    x_api_key: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
    x_operator_id: Annotated[str | None, Header()] = None,
) -> str:
    """Validate API key when require_auth=True and return operator identity for ownership checks."""
    expected = container.settings.devsquad_api_key.get_secret_value()
    provided = x_api_key
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()

    if container.settings.require_auth:
        if not provided or not secrets.compare_digest(provided, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing API key / Bearer token.",
            )

    return (x_operator_id or "local-operator").strip()[:120]
