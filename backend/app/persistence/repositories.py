"""Typed async data-access repositories for DevSquad AI persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import ApprovalStatus, IndexStatus, RunStatus, TaskStatus
from app.observability.redaction import SecretRedactor
from app.persistence.models import (
    AgentTaskModel,
    ApprovalRequestModel,
    ArtifactModel,
    IdempotencyRecordModel,
    IndexRevisionModel,
    ProjectModel,
    RunEventModel,
    UsageLedgerModel,
    WorkflowRunModel,
)


class DevSquadRepository:
    """Unified repository wrapping transactional operations across core entities."""

    def __init__(self, session: AsyncSession, redactor: SecretRedactor | None = None) -> None:
        self.session = session
        self.redactor = redactor or SecretRedactor()

    # --- Projects ---
    async def create_project(
        self,
        *,
        name: str,
        repo_url_or_path: str,
        is_remote_github: bool = False,
        github_repo_full_name: str | None = None,
        default_branch: str = "main",
        owner_id: str = "local-operator",
        execution_profiles: dict[str, Any] | None = None,
    ) -> ProjectModel:
        project = ProjectModel(
            name=name,
            repo_url_or_path=repo_url_or_path,
            is_remote_github=is_remote_github,
            github_repo_full_name=github_repo_full_name,
            default_branch=default_branch,
            owner_id=owner_id,
            execution_profiles=execution_profiles or {},
        )
        self.session.add(project)
        await self.session.flush()
        return project

    async def get_project(self, project_id: str, owner_id: str | None = None) -> ProjectModel | None:
        stmt = select(ProjectModel).where(ProjectModel.id == project_id)
        if owner_id is not None:
            stmt = stmt.where(ProjectModel.owner_id == owner_id)
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    async def list_projects(self, owner_id: str | None = None) -> list[ProjectModel]:
        stmt = select(ProjectModel).order_by(ProjectModel.created_at.desc())
        if owner_id is not None:
            stmt = stmt.where(ProjectModel.owner_id == owner_id)
        res = await self.session.execute(stmt)
        return list(res.scalars().all())

    # --- Index Revisions ---
    async def create_index_revision(
        self,
        *,
        project_id: str,
        revision_id: str,
        qdrant_collection: str,
        embedding_provider: str,
        embedding_model: str,
        embedding_dimension: int,
    ) -> IndexRevisionModel:
        rev = IndexRevisionModel(
            project_id=project_id,
            revision_id=revision_id,
            qdrant_collection=qdrant_collection,
            embedding_provider=embedding_provider,
            embedding_model=embedding_model,
            embedding_dimension=embedding_dimension,
            status=IndexStatus.RUNNING.value,
        )
        self.session.add(rev)
        await self.session.flush()
        return rev

    async def complete_index_revision(
        self,
        index_id: str,
        *,
        file_count: int,
        chunk_count: int,
        file_hashes: dict[str, str],
    ) -> IndexRevisionModel | None:
        rev = await self.session.get(IndexRevisionModel, index_id)
        if rev is None:
            return None
        rev.file_count = file_count
        rev.chunk_count = chunk_count
        rev.file_hashes = file_hashes
        rev.status = IndexStatus.READY.value
        rev.completed_at = datetime.now(UTC)
        await self.session.flush()
        return rev

    async def fail_index_revision(self, index_id: str, error_message: str) -> None:
        rev = await self.session.get(IndexRevisionModel, index_id)
        if rev is not None:
            rev.status = IndexStatus.FAILED.value
            rev.error_message = self.redactor.redact_text(error_message)
            rev.completed_at = datetime.now(UTC)
            await self.session.flush()

    async def get_latest_index_revision(
        self, project_id: str, *, ready_only: bool = False
    ) -> IndexRevisionModel | None:
        stmt = select(IndexRevisionModel).where(IndexRevisionModel.project_id == project_id)
        if ready_only:
            stmt = stmt.where(IndexRevisionModel.status == IndexStatus.READY.value)
        stmt = stmt.order_by(IndexRevisionModel.created_at.desc()).limit(1)
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    # --- Workflow Runs ---
    async def create_run(
        self,
        *,
        project_id: str,
        thread_id: str,
        feature_request: str,
        base_branch: str,
        budget_config: dict[str, Any],
        budget_consumed: dict[str, Any],
        issue_number: int | None = None,
        owner_id: str = "local-operator",
    ) -> WorkflowRunModel:
        run = WorkflowRunModel(
            project_id=project_id,
            thread_id=thread_id,
            feature_request=feature_request,
            issue_number=issue_number,
            base_branch=base_branch,
            status=RunStatus.QUEUED.value,
            budget_config=budget_config,
            budget_consumed=budget_consumed,
            owner_id=owner_id,
        )
        self.session.add(run)
        await self.session.flush()
        return run

    async def get_run(self, run_id: str, owner_id: str | None = None) -> WorkflowRunModel | None:
        stmt = select(WorkflowRunModel).where(WorkflowRunModel.id == run_id)
        if owner_id is not None:
            stmt = stmt.where(WorkflowRunModel.owner_id == owner_id)
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    async def list_runs(self, project_id: str | None = None) -> list[WorkflowRunModel]:
        stmt = select(WorkflowRunModel).order_by(WorkflowRunModel.created_at.desc())
        if project_id is not None:
            stmt = stmt.where(WorkflowRunModel.project_id == project_id)
        res = await self.session.execute(stmt)
        return list(res.scalars().all())

    async def update_run(self, run_id: str, **fields: Any) -> WorkflowRunModel | None:
        run = await self.session.get(WorkflowRunModel, run_id)
        if run is None:
            return None
        for key, value in fields.items():
            if hasattr(run, key):
                setattr(run, key, value)
        if fields.get("status") in {
            RunStatus.COMPLETED.value,
            RunStatus.FAILED.value,
            RunStatus.BLOCKED.value,
            RunStatus.CANCELLED.value,
        }:
            run.completed_at = datetime.now(UTC)
        run.updated_at = datetime.now(UTC)
        await self.session.flush()
        return run

    # --- Tasks ---
    async def upsert_tasks(self, run_id: str, task_dicts: list[dict[str, Any]]) -> list[AgentTaskModel]:
        existing_res = await self.session.execute(
            select(AgentTaskModel).where(AgentTaskModel.run_id == run_id)
        )
        by_key = {t.task_key: t for t in existing_res.scalars().all()}
        saved: list[AgentTaskModel] = []
        for item in task_dicts:
            key = item["task_id"]
            if key in by_key:
                model = by_key[key]
                model.title = item.get("title", model.title)
                model.description = item.get("description", model.description)
                model.assigned_role = item.get("assigned_role", model.assigned_role)
                model.depends_on = item.get("depends_on", model.depends_on)
                model.target_paths = item.get("target_paths", model.target_paths)
                model.status = str(item.get("status", model.status))
            else:
                model = AgentTaskModel(
                    run_id=run_id,
                    task_key=key,
                    title=item["title"],
                    description=item.get("description", ""),
                    assigned_role=item["assigned_role"],
                    depends_on=item.get("depends_on", []),
                    target_paths=item.get("target_paths", []),
                    status=str(item.get("status", TaskStatus.PENDING.value)),
                )
                self.session.add(model)
            saved.append(model)
        await self.session.flush()
        return saved

    async def list_tasks(self, run_id: str) -> list[AgentTaskModel]:
        res = await self.session.execute(
            select(AgentTaskModel)
            .where(AgentTaskModel.run_id == run_id)
            .order_by(AgentTaskModel.created_at.asc())
        )
        return list(res.scalars().all())

    # --- Monotonic SSE Events ---
    async def append_event(
        self,
        *,
        run_id: str,
        event_type: str,
        payload: dict[str, Any],
        agent_role: str | None = None,
        task_id: str | None = None,
    ) -> RunEventModel:
        max_seq_res = await self.session.execute(
            select(func.coalesce(func.max(RunEventModel.sequence_id), 0)).where(
                RunEventModel.run_id == run_id
            )
        )
        next_seq = int(max_seq_res.scalar_one()) + 1
        safe_payload = self.redactor.redact_obj(payload)
        event = RunEventModel(
            run_id=run_id,
            sequence_id=next_seq,
            event_type=event_type,
            agent_role=agent_role,
            task_id=task_id,
            payload=safe_payload,
        )
        self.session.add(event)
        await self.session.flush()
        return event

    async def list_events_after(self, run_id: str, after_sequence_id: int = 0) -> list[RunEventModel]:
        res = await self.session.execute(
            select(RunEventModel)
            .where(RunEventModel.run_id == run_id, RunEventModel.sequence_id > after_sequence_id)
            .order_by(RunEventModel.sequence_id.asc())
        )
        return list(res.scalars().all())

    # --- Artifacts ---
    async def create_artifact(
        self,
        *,
        run_id: str,
        kind: str,
        name: str,
        storage_path: str,
        content_sha256: str,
        size_bytes: int,
        metadata_json: dict[str, Any] | None = None,
    ) -> ArtifactModel:
        art = ArtifactModel(
            run_id=run_id,
            kind=kind,
            name=name,
            storage_path=storage_path,
            content_sha256=content_sha256,
            size_bytes=size_bytes,
            metadata_json=self.redactor.redact_obj(metadata_json or {}),
        )
        self.session.add(art)
        await self.session.flush()
        return art

    async def get_artifact(self, artifact_id: str) -> ArtifactModel | None:
        return await self.session.get(ArtifactModel, artifact_id)

    async def list_artifacts(self, run_id: str) -> list[ArtifactModel]:
        res = await self.session.execute(
            select(ArtifactModel)
            .where(ArtifactModel.run_id == run_id)
            .order_by(ArtifactModel.created_at.asc())
        )
        return list(res.scalars().all())

    # --- Human Approvals ---
    async def create_approval_request(
        self,
        *,
        run_id: str,
        target_repo: str,
        base_branch: str,
        head_branch: str,
        head_commit_sha: str,
        diff_sha256: str,
        pr_title: str,
        pr_body_markdown: str,
        changed_files: list[str],
        requested_actions: list[str],
    ) -> ApprovalRequestModel:
        # Invalidate any earlier pending approvals for this run
        await self.session.execute(
            update(ApprovalRequestModel)
            .where(
                ApprovalRequestModel.run_id == run_id,
                ApprovalRequestModel.status == ApprovalStatus.PENDING.value,
            )
            .values(status=ApprovalStatus.INVALIDATED.value)
        )
        approval = ApprovalRequestModel(
            run_id=run_id,
            target_repo=target_repo,
            base_branch=base_branch,
            head_branch=head_branch,
            head_commit_sha=head_commit_sha,
            diff_sha256=diff_sha256,
            pr_title=pr_title,
            pr_body_markdown=pr_body_markdown,
            changed_files=changed_files,
            requested_actions=requested_actions,
            status=ApprovalStatus.PENDING.value,
        )
        self.session.add(approval)
        await self.session.flush()
        return approval

    async def decide_approval(
        self,
        approval_id: str,
        *,
        status: ApprovalStatus,
        decided_by: str,
        reviewer_note: str | None = None,
    ) -> ApprovalRequestModel | None:
        approval = await self.session.get(ApprovalRequestModel, approval_id)
        if approval is None:
            return None
        approval.status = status.value
        approval.decided_by = decided_by
        approval.reviewer_note = reviewer_note
        approval.decided_at = datetime.now(UTC)
        await self.session.flush()
        return approval

    async def get_approval(self, approval_id: str) -> ApprovalRequestModel | None:
        return await self.session.get(ApprovalRequestModel, approval_id)

    async def list_approvals(self, run_id: str) -> list[ApprovalRequestModel]:
        res = await self.session.execute(
            select(ApprovalRequestModel)
            .where(ApprovalRequestModel.run_id == run_id)
            .order_by(ApprovalRequestModel.created_at.desc())
        )
        return list(res.scalars().all())

    async def invalidate_approvals_if_diff_changed(self, run_id: str, current_diff_sha256: str) -> int:
        res = await self.session.execute(
            update(ApprovalRequestModel)
            .where(
                ApprovalRequestModel.run_id == run_id,
                ApprovalRequestModel.status == ApprovalStatus.APPROVED.value,
                ApprovalRequestModel.diff_sha256 != current_diff_sha256,
            )
            .values(status=ApprovalStatus.INVALIDATED.value)
        )
        await self.session.flush()
        return int(getattr(res, "rowcount", 0) or 0)

    # --- Usage & Idempotency ---
    async def record_usage(
        self,
        *,
        run_id: str,
        agent_role: str,
        provider: str,
        model_name: str,
        input_tokens: int,
        output_tokens: int,
        latency_ms: int,
        estimated_cost_usd: float,
    ) -> UsageLedgerModel:
        entry = UsageLedgerModel(
            run_id=run_id,
            agent_role=agent_role,
            provider=provider,
            model_name=model_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            estimated_cost_usd=estimated_cost_usd,
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def get_idempotency_record(self, key: str) -> IdempotencyRecordModel | None:
        return await self.session.get(IdempotencyRecordModel, key)

    async def save_idempotency_record(
        self, *, key: str, run_id: str, operation: str, result_json: dict[str, Any]
    ) -> IdempotencyRecordModel:
        existing = await self.session.get(IdempotencyRecordModel, key)
        if existing is not None:
            return existing
        rec = IdempotencyRecordModel(
            idempotency_key=key,
            run_id=run_id,
            operation=operation,
            result_json=self.redactor.redact_obj(result_json),
        )
        self.session.add(rec)
        await self.session.flush()
        return rec
