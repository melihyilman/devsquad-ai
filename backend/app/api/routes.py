"""Complete REST and replayable SSE router implementing all Section 10 endpoints."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import SecretStr
from sse_starlette.sse import EventSourceResponse

from app.api.deps import AppContainer, get_container, get_operator_id
from app.api.schemas import (
    ApprovalDecisionRequest,
    ApprovalItemResponse,
    ArtifactItemResponse,
    ChatMessageItem,
    ClarificationInputRequest,
    CreateProjectRequest,
    CreateRunRequest,
    IndexStatusResponse,
    LLMSettingsResponse,
    LLMSettingsUpdateRequest,
    ProjectResponse,
    RunChatMessageRequest,
    RunDetailResponse,
    RunDiffResponse,
    TaskItemResponse,
)
from app.domain.contracts import BudgetConfig, BudgetLedger
from app.domain.enums import AgentRole, ApprovalStatus, RunStatus
from app.execution.policy import ExecutionPolicyEngine
from app.execution.workspace import resolve_safe_workspace_path
from app.persistence.models import WorkflowRunModel
from app.persistence.repositories import DevSquadRepository
from app.retrieval.exclusion import IngestionExclusionPolicy
from app.tools.gateway import ToolGateway, ToolRuntimeContext

router = APIRouter(prefix="/api")


@router.get("/health", tags=["system"])
async def health_check(container: Annotated[AppContainer, Depends(get_container)]) -> dict[str, Any]:
    demo_path = str((Path(__file__).resolve().parents[3] / "examples" / "demo-ecommerce").resolve())
    return {
        "status": "healthy",
        "env": container.settings.app_env,
        "llm_provider": container.settings.llm_provider,
        "llm_model": container.settings.llm_model,
        "embedding_provider": container.settings.embedding_provider,
        "embedding_model": container.settings.embedding_model,
        "sandbox_mode": container.settings.sandbox_mode,
        "demo_repo_path": demo_path,
    }


@router.get("/settings/llm", response_model=LLMSettingsResponse, tags=["system"])
async def get_llm_settings(
    container: Annotated[AppContainer, Depends(get_container)],
    _: Annotated[str, Depends(get_operator_id)],
) -> LLMSettingsResponse:
    s = container.settings
    has_key = bool(s.llm_api_key and s.llm_api_key.get_secret_value().strip())
    return LLMSettingsResponse(
        llm_provider=s.llm_provider,
        llm_model=s.llm_model,
        llm_base_url=s.llm_base_url,
        has_api_key=has_key,
    )


@router.put("/settings/llm", response_model=LLMSettingsResponse, tags=["system"])
async def update_llm_settings(
    body: LLMSettingsUpdateRequest,
    container: Annotated[AppContainer, Depends(get_container)],
    _: Annotated[str, Depends(get_operator_id)],
) -> LLMSettingsResponse:
    s = container.settings
    s.llm_provider = body.llm_provider
    s.llm_model = body.llm_model.strip()
    if body.llm_base_url is not None:
        s.llm_base_url = body.llm_base_url.strip() or None
    if body.llm_api_key is not None and body.llm_api_key.strip():
        s.llm_api_key = SecretStr(body.llm_api_key.strip())
    if s.llm_provider == "fake_scripted" and container.orchestrator.llm_factory.scripted_handler is None:
        from app.integrations.scripted_fixtures import build_default_scripted_demo_handler

        container.orchestrator.llm_factory.scripted_handler = build_default_scripted_demo_handler()

    has_key = bool(s.llm_api_key and s.llm_api_key.get_secret_value().strip())
    return LLMSettingsResponse(
        llm_provider=s.llm_provider,
        llm_model=s.llm_model,
        llm_base_url=s.llm_base_url,
        has_api_key=has_key,
    )


# --- Projects & Code RAG Indexing ---


@router.post("/projects", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED, tags=["projects"])
async def create_project(
    body: CreateProjectRequest,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> ProjectResponse:
    if body.create_from_scratch or not body.repo_url_or_path.strip():
        created_dir = await container.workspace_manager.create_greenfield_project(
            body.name, default_branch=body.default_branch
        )
        is_remote = False
        validated_src: Path | str = created_dir
    else:
        is_remote, validated_src = container.workspace_manager.validate_project_source(
            body.repo_url_or_path
        )
    gh_full = body.github_repo_full_name
    if is_remote and not gh_full and "github.com/" in str(validated_src):
        tail = str(validated_src).split("github.com/", 1)[1].rstrip("/")
        if tail.endswith(".git"):
            tail = tail[:-4]
        gh_full = tail

    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        project = await repo.create_project(
            name=body.name,
            repo_url_or_path=str(validated_src),
            is_remote_github=is_remote,
            github_repo_full_name=gh_full,
            default_branch=body.default_branch,
            owner_id=operator_id,
            execution_profiles=body.execution_profiles,
        )
        return _to_project_response(project)


@router.get("/projects", response_model=list[ProjectResponse], tags=["projects"])
async def list_projects(
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> list[ProjectResponse]:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        projects = await repo.list_projects(owner_id=operator_id)
        return [_to_project_response(p) for p in projects]


@router.get("/projects/{project_id}", response_model=ProjectResponse, tags=["projects"])
async def get_project(
    project_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> ProjectResponse:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        project = await repo.get_project(project_id, owner_id=operator_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        return _to_project_response(project)


@router.post(
    "/projects/{project_id}/index",
    response_model=IndexStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["indexing"],
)
async def trigger_project_index(
    project_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> IndexStatusResponse:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        project = await repo.get_project(project_id, owner_id=operator_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        idx_rev = await repo.create_index_revision(
            project_id=project.id,
            revision_id="resolving",
            qdrant_collection=container.retrieval.store.collection_name(),
            embedding_provider=container.retrieval.dense.provider_name,
            embedding_model=container.retrieval.dense.model_name,
            embedding_dimension=container.retrieval.dense.dimension,
        )
        idx_id = idx_rev.id

    job_id = await container.dispatcher.dispatch_index_project(project_id, idx_id)
    return IndexStatusResponse(
        id=idx_id,
        project_id=project_id,
        qdrant_collection=container.retrieval.store.collection_name(),
        embedding_provider=container.retrieval.dense.provider_name,
        embedding_model=container.retrieval.dense.model_name,
        embedding_dimension=container.retrieval.dense.dimension,
        status="running",
        job_id=job_id,
    )


@router.get("/projects/{project_id}/index", response_model=IndexStatusResponse, tags=["indexing"])
async def get_project_index_status(
    project_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> IndexStatusResponse:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        project = await repo.get_project(project_id, owner_id=operator_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        latest = await repo.get_latest_index_revision(project_id)
        if latest is None:
            return IndexStatusResponse(project_id=project_id, status="not_indexed")
        return IndexStatusResponse(
            id=latest.id,
            project_id=latest.project_id,
            revision_id=latest.revision_id,
            qdrant_collection=latest.qdrant_collection,
            embedding_provider=latest.embedding_provider,
            embedding_model=latest.embedding_model,
            embedding_dimension=latest.embedding_dimension,
            file_count=latest.file_count,
            chunk_count=latest.chunk_count,
            status=latest.status,
            error_message=latest.error_message,
            completed_at=latest.completed_at,
        )


# --- Workflow Runs ---


@router.post(
    "/projects/{project_id}/runs",
    response_model=RunDetailResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["runs"],
)
async def start_workflow_run(
    project_id: str,
    body: CreateRunRequest,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> RunDetailResponse:
    default_budget = BudgetConfig(
        max_agent_iterations=container.settings.max_agent_iterations,
        max_tool_calls=container.settings.max_tool_calls,
        max_repair_attempts=container.settings.max_repair_attempts,
        max_run_seconds=container.settings.max_run_seconds,
        max_run_tokens=container.settings.max_run_tokens,
        max_run_cost_usd=container.settings.max_run_cost_usd,
    )
    effective_budget = (
        body.budget_overrides.apply_to(default_budget)
        if body.budget_overrides
        else default_budget
    )
    ledger = BudgetLedger()
    thread_id = f"thread-{uuid.uuid4().hex[:16]}"

    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        project = await repo.get_project(project_id, owner_id=operator_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        base_branch = body.base_branch or project.default_branch
        run = await repo.create_run(
            project_id=project.id,
            thread_id=thread_id,
            feature_request=body.feature_request,
            base_branch=base_branch,
            budget_config=effective_budget.model_dump(mode="json"),
            budget_consumed=ledger.model_dump(mode="json"),
            issue_number=body.issue_number,
            owner_id=operator_id,
        )
        run_id = run.id
        detail = await _assemble_run_detail(repo, run)

    initial_state = {
        "run_id": run_id,
        "project_id": project_id,
        "feature_request": body.feature_request,
        "issue_number": body.issue_number,
        "budget": effective_budget.model_dump(mode="json"),
        "budget_consumed": ledger.model_dump(mode="json"),
    }
    await container.dispatcher.dispatch_workflow_run(
        run_id=run_id, thread_id=thread_id, initial_state=initial_state
    )
    return detail


@router.get("/runs", response_model=list[RunDetailResponse], tags=["runs"])
async def list_all_runs(
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
    project_id: Annotated[str | None, Query()] = None,
) -> list[RunDetailResponse]:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        runs = await repo.list_runs(project_id=project_id)
        owned = [r for r in runs if r.owner_id == operator_id]
        return [await _assemble_run_detail(repo, r) for r in owned]


@router.get("/runs/{run_id}", response_model=RunDetailResponse, tags=["runs"])
async def get_run_detail(
    run_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> RunDetailResponse:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
        return await _assemble_run_detail(repo, run)


@router.get("/runs/{run_id}/events", tags=["runs"])
async def stream_run_events(
    run_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
    after_seq: Annotated[int, Query(ge=0)] = 0,
    follow: Annotated[bool, Query(description="Stay connected for live SSE events.")] = True,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> EventSourceResponse:
    start_seq = after_seq
    if last_event_id and last_event_id.isdigit():
        start_seq = max(start_seq, int(last_event_id))

    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")

    async def _event_generator() -> Any:
        emitted_up_to = start_seq
        async with container.event_bus.subscribe(run_id) as live_queue:
            # 1. Replay durable historical events in strict monotonic order
            async with container.db.session() as session:
                repo = DevSquadRepository(session, container.redactor)
                historical = await repo.list_events_after(run_id, after_sequence_id=emitted_up_to)
                cur_run = await repo.get_run(run_id)
                cur_status = cur_run.status if cur_run else RunStatus.FAILED.value

            for ev in historical:
                emitted_up_to = ev.sequence_id
                payload_json = json.dumps(
                    {
                        "id": ev.id,
                        "run_id": ev.run_id,
                        "sequence_id": ev.sequence_id,
                        "event_type": ev.event_type,
                        "agent_role": ev.agent_role,
                        "task_id": ev.task_id,
                        "payload": ev.payload,
                        "timestamp": ev.created_at.isoformat(),
                    }
                )
                yield {
                    "id": str(ev.sequence_id),
                    "event": ev.event_type,
                    "data": payload_json,
                }

            if not follow or RunStatus(cur_status).is_terminal:
                return

            # 2. Stream live events deduplicated by sequence_id
            while True:
                try:
                    live_ev = await asyncio.wait_for(live_queue.get(), timeout=15.0)
                    seq = int(live_ev.get("sequence_id", 0))
                    if seq <= emitted_up_to:
                        continue
                    emitted_up_to = seq
                    ev_type = str(live_ev.get("event_type", "message"))
                    yield {
                        "id": str(seq),
                        "event": ev_type,
                        "data": json.dumps(live_ev),
                    }
                    if ev_type in {"run.completed", "run.failed", "run.blocked", "run.cancelled"}:
                        break
                except TimeoutError:
                    # Emit SSE keepalive comment and re-check terminal status
                    async with container.db.session() as session:
                        r_check = await DevSquadRepository(session).get_run(run_id)
                        if r_check is None or RunStatus(r_check.status).is_terminal:
                            break
                    yield {"comment": "keepalive"}

    return EventSourceResponse(_event_generator())


@router.get("/runs/{run_id}/diff", response_model=RunDiffResponse, tags=["runs"])
async def get_run_diff(
    run_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> RunDiffResponse:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")

    if not run.worktree_path or not run.base_commit_sha or not Path(run.worktree_path).is_dir():
        return RunDiffResponse(
            run_id=run_id,
            base_commit_sha=run.base_commit_sha,
            head_commit_sha=run.head_commit_sha,
            diff_sha256="",
            changed_files=run.changed_files or [],
            diff="",
        )

    diff_text, diff_sha, changed_files = await container.workspace_manager.get_diff_against_base(
        Path(run.worktree_path), run.base_commit_sha
    )
    return RunDiffResponse(
        run_id=run_id,
        base_commit_sha=run.base_commit_sha,
        head_commit_sha=run.head_commit_sha,
        diff_sha256=diff_sha,
        changed_files=changed_files,
        diff=container.redactor.redact_text(diff_text),
    )


@router.get("/runs/{run_id}/artifacts", response_model=list[ArtifactItemResponse], tags=["artifacts"])
async def list_run_artifacts(
    run_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> list[ArtifactItemResponse]:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
        arts = await repo.list_artifacts(run_id)
        return [
            ArtifactItemResponse(
                id=a.id,
                run_id=a.run_id,
                kind=a.kind,
                name=a.name,
                content_sha256=a.content_sha256,
                size_bytes=a.size_bytes,
                metadata=a.metadata_json,
                created_at=a.created_at,
            )
            for a in arts
        ]


@router.get("/runs/{run_id}/artifacts/{artifact_id}", tags=["artifacts"])
async def read_run_artifact_content(
    run_id: str,
    artifact_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> dict[str, Any]:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
        art = await repo.get_artifact(artifact_id)
        if art is None or art.run_id != run_id:
            raise HTTPException(status_code=404, detail="Artifact not found.")
        storage_path = art.storage_path
        kind = art.kind
        name = art.name

    text_payload = container.artifact_store.read_artifact_text(storage_path, max_chars=50_000)
    return {"id": artifact_id, "name": name, "kind": kind, **text_payload}


@router.post("/runs/{run_id}/input", response_model=RunDetailResponse, tags=["runs"])
async def submit_clarification_input(
    run_id: str,
    body: ClarificationInputRequest,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> RunDetailResponse:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
        if run.status != RunStatus.AWAITING_INPUT.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Run is in state {run.status!r}, not 'awaiting_input'.",
            )
        thread_id = run.thread_id
        detail = await _assemble_run_detail(repo, run)

    await container.dispatcher.dispatch_workflow_run(
        run_id=run_id, thread_id=thread_id, resume_value=body.answer
    )
    return detail


@router.post(
    "/runs/{run_id}/approvals/{approval_id}",
    response_model=RunDetailResponse,
    tags=["approvals"],
)
async def submit_human_approval(
    run_id: str,
    approval_id: str,
    body: ApprovalDecisionRequest,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> RunDetailResponse:
    status_map = {
        "approve": ApprovalStatus.APPROVED,
        "request_changes": ApprovalStatus.CHANGES_REQUESTED,
        "reject": ApprovalStatus.REJECTED,
    }
    mapped_status = status_map[body.decision]

    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
        if run.status != RunStatus.AWAITING_APPROVAL.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Run is in state {run.status!r}, not 'awaiting_approval'.",
            )
        approval = await repo.get_approval(approval_id)
        if approval is None or approval.run_id != run_id:
            raise HTTPException(status_code=404, detail="Approval request not found.")
        if approval.status != ApprovalStatus.PENDING.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Approval request is already {approval.status!r}.",
            )

        # Verify diff integrity before accepting an 'approve' decision
        if body.decision == "approve" and run.worktree_path and run.base_commit_sha:
            _, live_diff_sha, _ = await container.workspace_manager.get_diff_against_base(
                Path(run.worktree_path), run.base_commit_sha
            )
            if live_diff_sha != approval.diff_sha256:
                await repo.invalidate_approvals_if_diff_changed(run_id, live_diff_sha)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Workspace diff changed since approval was created; approval invalidated.",
                )

        await repo.decide_approval(
            approval_id,
            status=mapped_status,
            decided_by=operator_id,
            reviewer_note=body.note,
        )
        thread_id = run.thread_id
        detail = await _assemble_run_detail(repo, run)

    await container.dispatcher.dispatch_workflow_run(
        run_id=run_id,
        thread_id=thread_id,
        resume_value={
            "action": body.decision,
            "note": body.note or "",
            "remote": body.remote,
            "skip_remote_push": body.skip_remote_push,
        },
    )
    return detail


@router.post("/runs/{run_id}/cancel", response_model=RunDetailResponse, tags=["runs"])
async def cancel_workflow_run(
    run_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> RunDetailResponse:
    await container.event_bus.request_cancel(run_id)
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
        if not RunStatus(run.status).is_terminal:
            await repo.update_run(
                run_id,
                status=RunStatus.CANCELLED.value,
                failure_reason="Cancelled by user via API.",
            )
            ev = await repo.append_event(
                run_id=run_id,
                event_type="run.cancelled",
                payload={"cancelled_by": operator_id},
            )
            await container.event_bus.publish_event(
                run_id,
                {
                    "id": ev.id,
                    "run_id": run_id,
                    "sequence_id": ev.sequence_id,
                    "event_type": ev.event_type,
                    "payload": ev.payload,
                    "timestamp": ev.created_at.isoformat(),
                },
            )
        updated = await repo.get_run(run_id)
        assert updated is not None
        return await _assemble_run_detail(repo, updated)


@router.post("/runs/{run_id}/resume", response_model=RunDetailResponse, tags=["runs"])
async def resume_workflow_run(
    run_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> RunDetailResponse:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
        if run.status in {
            RunStatus.COMPLETED.value,
            RunStatus.AWAITING_INPUT.value,
            RunStatus.AWAITING_APPROVAL.value,
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot generic-resume run in state {run.status!r}; use /input or /approvals if waiting on human.",
            )
        await repo.update_run(run_id, status=RunStatus.RUNNING.value, failure_reason=None)
        thread_id = run.thread_id
        detail = await _assemble_run_detail(repo, run)

    await container.dispatcher.dispatch_workflow_run(run_id=run_id, thread_id=thread_id)
    return detail


# --- Workspace File Explorer & Interactive Multi-Turn Squad Consultation / Modification ---


@router.get("/runs/{run_id}/files", tags=["workspace"])
async def list_run_workspace_files(
    run_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> dict[str, Any]:
    async with container.db.session() as session:
        run = await DevSquadRepository(session, container.redactor).get_run(
            run_id, owner_id=operator_id
        )
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
    if not run.worktree_path or not Path(run.worktree_path).is_dir():
        return {"run_id": run_id, "files": []}
    wt = Path(run.worktree_path)
    policy = IngestionExclusionPolicy(wt)
    files = [rel for rel, _ in policy.iter_eligible_files()]
    return {"run_id": run_id, "files": files}


@router.get("/runs/{run_id}/files/content", tags=["workspace"])
async def read_run_workspace_file(
    run_id: str,
    path: Annotated[str, Query(min_length=1)],
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> dict[str, Any]:
    async with container.db.session() as session:
        run = await DevSquadRepository(session, container.redactor).get_run(
            run_id, owner_id=operator_id
        )
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
    if not run.worktree_path or not Path(run.worktree_path).is_dir():
        raise HTTPException(status_code=404, detail="Workspace not initialized.")
    resolved = resolve_safe_workspace_path(Path(run.worktree_path), path)
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="File not found.")
    raw = resolved.read_text(encoding="utf-8", errors="replace")
    return {
        "path": path,
        "content": container.redactor.redact_text(raw[:40_000]),
        "truncated": len(raw) > 40_000,
    }


@router.get("/runs/{run_id}/messages", response_model=list[ChatMessageItem], tags=["chat"])
async def list_run_chat_messages(
    run_id: str,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> list[ChatMessageItem]:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
        events = await repo.list_events_after(run_id, 0)

    messages: list[ChatMessageItem] = []
    for ev in events:
        if ev.event_type in {"chat.user", "chat.assistant"}:
            role_label: Any = "user" if ev.event_type == "chat.user" else "assistant"
            messages.append(
                ChatMessageItem(
                    id=ev.id,
                    sequence_id=ev.sequence_id,
                    role=role_label,
                    content=str(ev.payload.get("content", "")),
                    citations=list(ev.payload.get("citations") or []),
                    proposals=list(ev.payload.get("proposals") or []),
                    follow_up_run_id=ev.payload.get("follow_up_run_id"),
                    timestamp=ev.created_at,
                )
            )
    return messages


@router.post("/runs/{run_id}/messages", response_model=ChatMessageItem, tags=["chat"])
async def post_run_chat_message(
    run_id: str,
    body: RunChatMessageRequest,
    container: Annotated[AppContainer, Depends(get_container)],
    operator_id: Annotated[str, Depends(get_operator_id)],
) -> ChatMessageItem:
    msg_text = body.message.strip()
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        run = await repo.get_run(run_id, owner_id=operator_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Workflow run not found.")
        project = await repo.get_project(run.project_id)
        latest_idx = await repo.get_latest_index_revision(run.project_id, ready_only=True)
        approvals = await repo.list_approvals(run_id)
        run_status = run.status
        thread_id = run.thread_id
        project_id = run.project_id
        base_branch = run.base_branch
        wt_str = run.worktree_path
        base_sha = run.base_commit_sha or ""
        changed_files = list(run.changed_files or [])
        design_json = run.technical_design_json
        pending_approval = next(
            (a for a in approvals if a.status == ApprovalStatus.PENDING.value), None
        )

    await _record_and_broadcast_event(
        container,
        run_id=run_id,
        event_type="chat.user",
        payload={"content": msg_text, "mode": body.mode},
    )

    effective_mode = _classify_turn_mode(msg_text, body.mode)
    citations: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []
    follow_up_run_id: str | None = None

    # 1. Answer waiting Product Owner clarification interrupt
    if run_status == RunStatus.AWAITING_INPUT.value and effective_mode != "consult":
        await container.dispatcher.dispatch_workflow_run(
            run_id=run_id, thread_id=thread_id, resume_value=msg_text
        )
        reply_text = "Clarification received — resuming the Product Owner & LangGraph pipeline now."

    # 2. Code Fix / Refinement / Feature Implementation (`effective_mode == "modify"`)
    elif effective_mode == "modify":
        if run_status == RunStatus.AWAITING_APPROVAL.value and pending_approval is not None:
            async with container.db.session() as session:
                repo = DevSquadRepository(session, container.redactor)
                await repo.decide_approval(
                    pending_approval.id,
                    status=ApprovalStatus.CHANGES_REQUESTED,
                    decided_by=operator_id,
                    reviewer_note=msg_text,
                )
            await container.dispatcher.dispatch_workflow_run(
                run_id=run_id,
                thread_id=thread_id,
                resume_value={"action": "request_changes", "note": msg_text},
            )
            reply_text = (
                "Routed your change request directly into the active Supervisor -> Developer -> QA -> Reviewer loop! "
                "Watch the Live Activity & Diff tabs as the agents modify the workspace files and re-run tests."
            )
        else:
            # Ensure previous approved/worktree state is promoted if completed, then launch iterative run
            if wt_str and Path(wt_str).is_dir() and project is not None:
                await container.workspace_manager.sync_worktree_to_main_repo(
                    worktree_path=Path(wt_str),
                    project_id=project.id,
                    repo_url_or_path=project.repo_url_or_path,
                    base_branch=base_branch,
                )
            new_thread = f"thread-{uuid.uuid4().hex[:16]}"
            budget_cfg = BudgetConfig()
            budget_led = BudgetLedger()
            async with container.db.session() as session:
                repo = DevSquadRepository(session, container.redactor)
                new_run = await repo.create_run(
                    project_id=project_id,
                    thread_id=new_thread,
                    feature_request=msg_text,
                    base_branch=base_branch,
                    budget_config=budget_cfg.model_dump(mode="json"),
                    budget_consumed=budget_led.model_dump(mode="json"),
                    owner_id=operator_id,
                )
                follow_up_run_id = new_run.id
            await container.dispatcher.dispatch_workflow_run(
                run_id=follow_up_run_id,
                thread_id=new_thread,
                initial_state={
                    "run_id": follow_up_run_id,
                    "project_id": project_id,
                    "feature_request": msg_text,
                    "budget": budget_cfg.model_dump(mode="json"),
                    "budget_consumed": budget_led.model_dump(mode="json"),
                },
            )
            reply_text = (
                f"Started iterative code modification run `#{follow_up_run_id[:8]}` on the evolved codebase! "
                "Switching view so you can watch the squad edit, test, and review live."
            )

    # 3. Consultative UI/UX Critique, Brainstorming & Improvement Proposals (`effective_mode == "consult"`)
    else:
        if wt_str and Path(wt_str).is_dir() and project is not None:
            async def _sink(ev_type: str, payload: dict[str, Any], role: AgentRole | None) -> None:
                await _record_and_broadcast_event(
                    container,
                    run_id=run_id,
                    event_type=ev_type,
                    payload=payload,
                    agent_role=role.value if role else None,
                )

            ctx = ToolRuntimeContext(
                run_id=run_id,
                project_id=project.id,
                repository_id=project.id,
                revision_id=latest_idx.revision_id if latest_idx else base_sha,
                base_commit_sha=base_sha,
                base_branch=base_branch,
                worktree_path=Path(wt_str),
                repo_url_or_path=project.repo_url_or_path,
                is_remote_github=project.is_remote_github,
                github_repo_full_name=project.github_repo_full_name,
                project_profiles=project.execution_profiles or {},
                base_file_hashes=latest_idx.file_hashes if latest_idx else {},
                settings=container.settings,
                db=container.db,
                workspace_manager=container.workspace_manager,
                sandbox_runner=container.orchestrator.sandbox_runner,
                artifact_store=container.artifact_store,
                retrieval_service=container.retrieval,
                github_adapter=container.orchestrator.github_adapter,
                policy=ExecutionPolicyEngine(),
                redactor=container.redactor,
                budget_config=BudgetConfig(),
                budget_ledger=BudgetLedger(),
                event_sink=_sink,
            )
            consult_report = await container.orchestrator.agents.run_ui_ux_and_product_consultation(
                question=msg_text,
                state={
                    "feature_request": msg_text,
                    "changed_files": changed_files,
                    "technical_design": design_json or {},
                },
                gateway=ToolGateway(ctx),
            )
            citations = ctx.collected_citations[:6]
            proposals = [p.model_dump(mode="json") for p in consult_report.proposals]
            reply_text = (
                f"**UI/UX & Product Critique:** {consult_report.ui_ux_critique}\n\n"
                f"**Architecture Notes:** {consult_report.architecture_and_code_notes}\n\n"
                f"**Squad Recommendation:** {consult_report.overall_recommendation}"
            )
        else:
            reply_text = "Workspace is still initializing; send your question again once indexing finishes."

    assistant_ev = await _record_and_broadcast_event(
        container,
        run_id=run_id,
        event_type="chat.assistant",
        payload={
            "content": reply_text,
            "citations": citations,
            "proposals": proposals,
            "follow_up_run_id": follow_up_run_id,
        },
        agent_role=AgentRole.UI_UX_REVIEWER.value if proposals else AgentRole.SUPERVISOR.value,
    )
    return ChatMessageItem(
        id=assistant_ev.id,
        sequence_id=assistant_ev.sequence_id,
        role="assistant",
        content=reply_text,
        citations=citations,
        proposals=proposals,
        follow_up_run_id=follow_up_run_id,
        timestamp=assistant_ev.created_at,
    )


# --- Helpers ---


async def _record_and_broadcast_event(
    container: AppContainer,
    *,
    run_id: str,
    event_type: str,
    payload: dict[str, Any],
    agent_role: str | None = None,
) -> Any:
    async with container.db.session() as session:
        repo = DevSquadRepository(session, container.redactor)
        ev = await repo.append_event(
            run_id=run_id,
            event_type=event_type,
            payload=payload,
            agent_role=agent_role,
        )
    await container.event_bus.publish_event(
        run_id,
        {
            "id": ev.id,
            "run_id": run_id,
            "sequence_id": ev.sequence_id,
            "event_type": ev.event_type,
            "agent_role": ev.agent_role,
            "payload": ev.payload,
            "timestamp": ev.created_at.isoformat(),
        },
    )
    return ev


def _classify_turn_mode(message: str, explicit_mode: str) -> str:
    if explicit_mode in {"consult", "modify"}:
        return explicit_mode
    lower = message.lower()
    if "?" in message or any(
        kw in lower
        for kw in (
            "yapmalı",
            "yapmalımıyız",
            "nasıl geliştirebiliriz",
            "neler önerirsin",
            "incele",
            "should we",
            "how can we improve",
            "what do you think",
            "brainstorm",
            "suggest",
        )
    ):
        return "consult"
    if any(
        kw in lower
        for kw in (
            "uygula",
            "düzelt",
            "değiştir",
            "ekle",
            "kaldır",
            "güncelle",
            "implement",
            "fix",
            "update",
            "refactor",
            "add ",
            "upgrade ",
        )
    ):
        return "modify"
    return "consult"


def _to_project_response(project: Any) -> ProjectResponse:
    return ProjectResponse(
        id=project.id,
        name=project.name,
        repo_url_or_path=project.repo_url_or_path,
        is_remote_github=project.is_remote_github,
        github_repo_full_name=project.github_repo_full_name,
        default_branch=project.default_branch,
        owner_id=project.owner_id,
        execution_profiles=project.execution_profiles or {},
        created_at=project.created_at,
    )


async def _assemble_run_detail(
    repo: DevSquadRepository, run: WorkflowRunModel
) -> RunDetailResponse:
    tasks = await repo.list_tasks(run.id)
    approvals = await repo.list_approvals(run.id)
    return RunDetailResponse(
        id=run.id,
        project_id=run.project_id,
        thread_id=run.thread_id,
        feature_request=run.feature_request,
        issue_number=run.issue_number,
        base_branch=run.base_branch,
        head_branch=run.head_branch,
        base_commit_sha=run.base_commit_sha,
        head_commit_sha=run.head_commit_sha,
        status=run.status,
        current_agent=run.current_agent,
        pending_questions=run.pending_questions or [],
        requirements=run.requirements_json,
        technical_design=run.technical_design_json,
        retrieval_evidence=run.retrieval_evidence_json or [],
        changed_files=run.changed_files or [],
        test_report=run.test_report_json,
        review_report=run.review_report_json,
        pr_draft=run.pr_draft_json,
        tasks=[
            TaskItemResponse(
                task_id=t.task_key,
                title=t.title,
                description=t.description,
                assigned_role=t.assigned_role,
                depends_on=t.depends_on or [],
                target_paths=t.target_paths or [],
                status=t.status,
                result_summary=t.result_summary,
            )
            for t in tasks
        ],
        approvals=[
            ApprovalItemResponse(
                id=a.id,
                target_repo=a.target_repo,
                base_branch=a.base_branch,
                head_branch=a.head_branch,
                head_commit_sha=a.head_commit_sha,
                diff_sha256=a.diff_sha256,
                pr_title=a.pr_title,
                pr_body_markdown=a.pr_body_markdown,
                changed_files=a.changed_files or [],
                requested_actions=a.requested_actions or [],
                status=a.status,
                decided_by=a.decided_by,
                reviewer_note=a.reviewer_note,
                created_at=a.created_at,
                decided_at=a.decided_at,
            )
            for a in approvals
        ],
        budget_config=run.budget_config or {},
        budget_consumed=run.budget_consumed or {},
        pull_request_url=run.pull_request_url,
        failure_reason=run.failure_reason,
        created_at=run.created_at,
        updated_at=run.updated_at,
        completed_at=run.completed_at,
    )
