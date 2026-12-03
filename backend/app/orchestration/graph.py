"""Stateful LangGraph multi-agent workflow runtime with bounded repair loops and HITL interrupts."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.agents.base import RoleAgentExecutor
from app.agents.roles import DevSquadAgents, ensure_default_tasks
from app.config import Settings
from app.domain.contracts import BudgetConfig, BudgetLedger
from app.domain.enums import AgentRole, RunStatus, TaskStatus
from app.domain.errors import BudgetExhaustedError, DevSquadError, RunCancelledError
from app.execution.artifacts import ArtifactStore
from app.execution.policy import ExecutionPolicyEngine
from app.execution.sandbox import SandboxRunner
from app.execution.workspace import WorkspaceManager
from app.integrations.github_client import GitHubAdapter
from app.integrations.llm_factory import LLMFactory
from app.observability.redaction import SecretRedactor
from app.orchestration.checkpointer import open_checkpointer
from app.orchestration.state import WorkflowState
from app.persistence.db import DatabaseManager
from app.persistence.repositories import DevSquadRepository
from app.retrieval.service import CodeRetrievalService
from app.tools.catalog import _define_all_tool_specs
from app.tools.gateway import ToolGateway, ToolRuntimeContext

LiveEventBroadcaster = Callable[[str, dict[str, Any]], Awaitable[None]]
CancelCheckFn = Callable[[str], Awaitable[bool]]


class DevSquadOrchestrator:
    """Compiles and executes the stateful DevSquad AI LangGraph workflow."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: DatabaseManager,
        retrieval_service: CodeRetrievalService,
        llm_factory: LLMFactory,
        broadcaster: LiveEventBroadcaster | None = None,
        cancel_checker: CancelCheckFn | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.retrieval = retrieval_service
        self.llm_factory = llm_factory
        self.redactor = SecretRedactor(settings.collect_secret_values())
        self.workspace_manager = WorkspaceManager(settings)
        self.sandbox_runner = SandboxRunner(settings, self.redactor)
        self.artifact_store = ArtifactStore(settings, self.redactor)
        self.github_adapter = GitHubAdapter(settings, self.redactor)
        self.agents = DevSquadAgents(RoleAgentExecutor(llm_factory))
        self.broadcaster = broadcaster
        self.cancel_checker = cancel_checker
        # Keep per-run runtime context hydrated across graph nodes in the active worker turn
        self._runtime_contexts: dict[str, ToolRuntimeContext] = {}

    async def _emit(
        self,
        run_id: str,
        event_type: str,
        payload: dict[str, Any],
        agent_role: AgentRole | None = None,
        task_id: str | None = None,
    ) -> None:
        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            ev = await repo.append_event(
                run_id=run_id,
                event_type=event_type,
                payload=payload,
                agent_role=agent_role.value if agent_role else None,
                task_id=task_id,
            )
            serialized = {
                "id": ev.id,
                "run_id": ev.run_id,
                "sequence_id": ev.sequence_id,
                "event_type": ev.event_type,
                "agent_role": ev.agent_role,
                "task_id": ev.task_id,
                "payload": ev.payload,
                "timestamp": ev.created_at.isoformat(),
            }
        if self.broadcaster is not None:
            await self.broadcaster(run_id, serialized)

    async def _assert_not_cancelled_and_within_budget(self, state: WorkflowState) -> None:
        run_id = state["run_id"]
        if self.cancel_checker is not None and await self.cancel_checker(run_id):
            raise RunCancelledError("Workflow cancelled by user request.")

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            run_row = await repo.get_run(run_id)
            if run_row is not None and run_row.status == RunStatus.CANCELLED.value:
                raise RunCancelledError("Workflow is marked cancelled.")

        ctx = await self._get_or_restore_context(state)
        started_dt = datetime.fromisoformat(ctx.budget_ledger.started_at_iso)
        elapsed = (datetime.now(UTC) - started_dt).total_seconds()
        LLMFactory.enforce_budget_limits(ctx.budget_config, ctx.budget_ledger, elapsed)

    async def _get_or_restore_context(self, state: WorkflowState) -> ToolRuntimeContext:
        run_id = state["run_id"]
        if run_id in self._runtime_contexts:
            return self._runtime_contexts[run_id]

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            run_row = await repo.get_run(run_id)
            if run_row is None:
                raise DevSquadError(f"Workflow run {run_id} not found in database.")
            project = await repo.get_project(run_row.project_id)
            if project is None:
                raise DevSquadError(f"Project {run_row.project_id} not found in database.")
            latest_idx = await repo.get_latest_index_revision(project.id, ready_only=True)
            approvals = await repo.list_approvals(run_id)

        wt_str = state.get("worktree_path") or run_row.worktree_path
        if not wt_str:
            raise DevSquadError("Workspace worktree_path not yet initialized.")
        wt_path = Path(wt_str).resolve()
        base_sha = state.get("base_commit_sha") or run_row.base_commit_sha or ""
        rev_id = latest_idx.revision_id if latest_idx else base_sha
        file_hashes = latest_idx.file_hashes if latest_idx else {}

        budget_cfg = BudgetConfig.model_validate(state.get("budget") or run_row.budget_config or {})
        budget_led = BudgetLedger.model_validate(
            state.get("budget_consumed") or run_row.budget_consumed or {}
        )

        async def _sink(ev_type: str, payload: dict[str, Any], role: AgentRole | None) -> None:
            await self._emit(run_id, ev_type, payload, agent_role=role)

        ctx = ToolRuntimeContext(
            run_id=run_id,
            project_id=project.id,
            repository_id=project.id,
            revision_id=rev_id,
            base_commit_sha=base_sha,
            base_branch=run_row.base_branch,
            worktree_path=wt_path,
            repo_url_or_path=project.repo_url_or_path,
            is_remote_github=project.is_remote_github,
            github_repo_full_name=project.github_repo_full_name,
            project_profiles=project.execution_profiles or {},
            base_file_hashes=file_hashes,
            settings=self.settings,
            db=self.db,
            workspace_manager=self.workspace_manager,
            sandbox_runner=self.sandbox_runner,
            artifact_store=self.artifact_store,
            retrieval_service=self.retrieval,
            github_adapter=self.github_adapter,
            policy=ExecutionPolicyEngine(),
            redactor=self.redactor,
            budget_config=budget_cfg,
            budget_ledger=budget_led,
            event_sink=_sink,
            active_approval_id=approvals[0].id if approvals else state.get("approval_request_id"),
        )
        self._runtime_contexts[run_id] = ctx
        return ctx

    def build_state_graph(self) -> StateGraph:
        """Construct the stateful LangGraph matching Section 6's architecture."""
        graph = StateGraph(WorkflowState)

        graph.add_node("prepare_workspace", self._node_prepare_workspace)
        graph.add_node("index_and_baseline", self._node_index_and_baseline)
        graph.add_node("product_owner", self._node_product_owner)
        graph.add_node("clarify_interrupt", self._node_clarify_interrupt)
        graph.add_node("architect", self._node_architect)
        graph.add_node("supervisor", self._node_supervisor)
        graph.add_node("backend_dev", self._node_backend_dev)
        graph.add_node("frontend_dev", self._node_frontend_dev)
        graph.add_node("qa_engineer", self._node_qa_engineer)
        graph.add_node("analyze_failures", self._node_analyze_failures)
        graph.add_node("code_reviewer", self._node_code_reviewer)
        graph.add_node("devops_prepare", self._node_devops_prepare)
        graph.add_node("human_approval_interrupt", self._node_human_approval_interrupt)
        graph.add_node("devops_publish", self._node_devops_publish)
        graph.add_node("terminal_failed", self._node_terminal_failed)
        graph.add_node("terminal_cancelled", self._node_terminal_cancelled)

        graph.add_edge(START, "prepare_workspace")
        graph.add_edge("prepare_workspace", "index_and_baseline")
        graph.add_edge("index_and_baseline", "product_owner")

        graph.add_conditional_edges(
            "product_owner",
            self._route_after_po,
            {
                "clarify": "clarify_interrupt",
                "architect": "architect",
            },
        )
        graph.add_edge("clarify_interrupt", "product_owner")
        graph.add_edge("architect", "supervisor")

        graph.add_conditional_edges(
            "supervisor",
            self._route_from_supervisor,
            {
                "backend_dev": "backend_dev",
                "frontend_dev": "frontend_dev",
                "qa_engineer": "qa_engineer",
                "blocked": "terminal_failed",
            },
        )
        graph.add_edge("backend_dev", "supervisor")
        graph.add_edge("frontend_dev", "supervisor")

        graph.add_conditional_edges(
            "qa_engineer",
            self._route_after_qa,
            {
                "passed": "code_reviewer",
                "failed": "analyze_failures",
            },
        )

        graph.add_conditional_edges(
            "code_reviewer",
            self._route_after_reviewer,
            {
                "approved": "devops_prepare",
                "changes_requested": "analyze_failures",
            },
        )

        graph.add_conditional_edges(
            "analyze_failures",
            self._route_after_failure_analysis,
            {
                "retry": "supervisor",
                "exhausted": "terminal_failed",
            },
        )

        graph.add_edge("devops_prepare", "human_approval_interrupt")
        graph.add_conditional_edges(
            "human_approval_interrupt",
            self._route_after_human_approval,
            {
                "publish": "devops_publish",
                "request_changes": "analyze_failures",
                "rejected": "terminal_cancelled",
                "invalidated": "devops_prepare",
            },
        )

        graph.add_edge("devops_publish", END)
        graph.add_edge("terminal_failed", END)
        graph.add_edge("terminal_cancelled", END)
        return graph

    # --- Node Implementations ---

    async def _node_prepare_workspace(self, state: WorkflowState) -> dict[str, Any]:
        run_id = state["run_id"]
        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            run_row = await repo.get_run(run_id)
            if run_row is None:
                raise DevSquadError(f"Run {run_id} missing")
            project = await repo.get_project(run_row.project_id)
            if project is None:
                raise DevSquadError(f"Project {run_row.project_id} missing")
            await repo.update_run(run_id, status=RunStatus.PREPARING.value, current_agent="workspace")

        prepared = await self.workspace_manager.create_isolated_worktree(
            run_id=run_id,
            project_id=project.id,
            repo_url_or_path=project.repo_url_or_path,
            base_branch=run_row.base_branch,
        )
        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(
                run_id,
                base_commit_sha=prepared.base_commit_sha,
                worktree_path=str(prepared.worktree_path),
            )
        await self._emit(
            run_id,
            "workspace.prepared",
            {
                "base_commit_sha": prepared.base_commit_sha,
                "base_branch": prepared.base_branch,
            },
        )
        return {
            "project_id": project.id,
            "repository_id": project.id,
            "base_branch": prepared.base_branch,
            "base_commit_sha": prepared.base_commit_sha,
            "workspace_id": f"ws-{run_id[:8]}",
            "worktree_path": str(prepared.worktree_path),
            "current_revision": prepared.base_commit_sha,
            "status": RunStatus.INDEXING.value,
        }

    async def _node_index_and_baseline(self, state: WorkflowState) -> dict[str, Any]:
        run_id = state["run_id"]
        project_id = state["project_id"]
        wt_path = Path(state["worktree_path"])
        base_sha = state["base_commit_sha"]

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(run_id, status=RunStatus.INDEXING.value, current_agent="indexer")
            prev_rev = await repo.get_latest_index_revision(project_id, ready_only=True)
            prev_hashes = prev_rev.file_hashes if prev_rev else None
            idx_row = await repo.create_index_revision(
                project_id=project_id,
                revision_id=base_sha,
                qdrant_collection=self.retrieval.store.collection_name(),
                embedding_provider=self.retrieval.dense.provider_name,
                embedding_model=self.retrieval.dense.model_name,
                embedding_dimension=self.retrieval.dense.dimension,
            )
            idx_id = idx_row.id

        summary = await self.retrieval.index_repository(
            repo_root=wt_path,
            project_id=project_id,
            repository_id=project_id,
            revision_id=base_sha,
            previous_file_hashes=prev_hashes,
        )
        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.complete_index_revision(
                idx_id,
                file_count=summary.total_eligible_files,
                chunk_count=summary.upserted_chunks,
                file_hashes=summary.file_hashes,
            )
            await repo.update_run(run_id, status=RunStatus.RUNNING.value)

        # Force context refresh so new index hashes are bound
        self._runtime_contexts.pop(run_id, None)
        ctx = await self._get_or_restore_context(state)

        # Measure baseline Python tests when tests/ exists at root or backend/tests/
        baseline_ref = ""
        if (wt_path / "tests").is_dir() or (wt_path / "backend" / "tests").is_dir():
            prof_name = (
                "python_pytest_backend" if (wt_path / "backend" / "tests").is_dir() else "python_pytest"
            )
            try:
                profile = self.sandbox_runner.resolve_profile(
                    prof_name, expected_category="test", project_profiles=ctx.project_profiles
                )
                base_res = await self.sandbox_runner.execute_profile(
                    worktree_path=wt_path, profile=profile
                )
                stored = self.artifact_store.write_text_artifact(
                    run_id=run_id,
                    kind="baseline_test_log",
                    filename="baseline_tests.log",
                    content=f"Exit: {base_res.exit_code}\n{base_res.stdout}\n{base_res.stderr}",
                )
                async with self.db.session() as session:
                    repo = DevSquadRepository(session, self.redactor)
                    art = await repo.create_artifact(
                        run_id=run_id,
                        kind="baseline_test_log",
                        name=stored.name,
                        storage_path=str(stored.storage_path),
                        content_sha256=stored.content_sha256,
                        size_bytes=stored.size_bytes,
                        metadata_json={"exit_code": base_res.exit_code},
                    )
                    baseline_ref = art.id
            except Exception:
                baseline_ref = ""

        await self._emit(
            run_id,
            "index.completed",
            {
                "revision_id": base_sha,
                "eligible_files": summary.total_eligible_files,
                "upserted_chunks": summary.upserted_chunks,
                "baseline_test_artifact": baseline_ref,
            },
        )
        return {
            "baseline_test_report_ref": baseline_ref,
            "status": RunStatus.RUNNING.value,
        }

    async def _node_product_owner(self, state: WorkflowState) -> dict[str, Any]:
        await self._assert_not_cancelled_and_within_budget(state)
        ctx = await self._get_or_restore_context(state)
        gateway = ToolGateway(ctx)

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(
                state["run_id"], status=RunStatus.RUNNING.value, current_agent=AgentRole.PRODUCT_OWNER.value
            )

        spec = await self.agents.run_product_owner(dict(state), gateway)
        req_dict = spec.model_dump(mode="json")

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(
                state["run_id"],
                requirements_json=req_dict,
                pending_questions=spec.blocking_questions,
                budget_consumed=ctx.budget_ledger.model_dump(mode="json"),
            )

        return {
            "requirements": req_dict,
            "pending_questions": spec.blocking_questions,
            "budget_consumed": ctx.budget_ledger.model_dump(mode="json"),
        }

    async def _node_clarify_interrupt(self, state: WorkflowState) -> dict[str, Any]:
        run_id = state["run_id"]
        questions = state.get("pending_questions") or []
        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(run_id, status=RunStatus.AWAITING_INPUT.value)

        await self._emit(
            run_id,
            "run.awaiting_input",
            {"questions": questions},
            agent_role=AgentRole.PRODUCT_OWNER,
        )

        # Native LangGraph durable interrupt — execution pauses until resumed with user answer!
        answer = interrupt({"type": "clarification_required", "questions": questions})
        clarifications = list(state.get("user_clarifications") or [])
        clarifications.append(str(answer))

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(
                run_id, status=RunStatus.RUNNING.value, pending_questions=[]
            )
        await self._emit(run_id, "run.input_received", {"clarification": str(answer)})
        return {
            "user_clarifications": clarifications,
            "pending_questions": [],
            "status": RunStatus.RUNNING.value,
        }

    async def _node_architect(self, state: WorkflowState) -> dict[str, Any]:
        await self._assert_not_cancelled_and_within_budget(state)
        ctx = await self._get_or_restore_context(state)
        gateway = ToolGateway(ctx)

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(state["run_id"], current_agent=AgentRole.ARCHITECT.value)

        design = await self.agents.run_architect(dict(state), gateway)
        design_dict = design.model_dump(mode="json")

        from app.domain.contracts import RequirementsSpec

        req_spec = RequirementsSpec.model_validate(state["requirements"])
        normalized_tasks = ensure_default_tasks(req_spec, design.frontend_needed)

        evidence = list(state.get("retrieval_evidence") or []) + ctx.collected_citations
        ctx.collected_citations.clear()

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.upsert_tasks(state["run_id"], normalized_tasks)
            await repo.update_run(
                state["run_id"],
                technical_design_json=design_dict,
                retrieval_evidence_json=evidence[:40],
                budget_consumed=ctx.budget_ledger.model_dump(mode="json"),
            )

        return {
            "technical_design": design_dict,
            "tasks": normalized_tasks,
            "retrieval_evidence": evidence[:40],
            "tool_result_refs": list(ctx.collected_tool_refs),
            "budget_consumed": ctx.budget_ledger.model_dump(mode="json"),
        }

    async def _node_supervisor(self, state: WorkflowState) -> dict[str, Any]:
        try:
            await self._assert_not_cancelled_and_within_budget(state)
        except BudgetExhaustedError as exc:
            return {
                "next_role": "blocked",
                "failure_reason": str(exc),
            }

        decision = self.agents.schedule_next_supervisor_step(dict(state))
        tasks = [dict(t) for t in (state.get("tasks") or [])]
        if decision.active_task_id:
            for t in tasks:
                if t["task_id"] == decision.active_task_id:
                    t["status"] = TaskStatus.IN_PROGRESS.value

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.upsert_tasks(state["run_id"], tasks)
            await repo.update_run(state["run_id"], current_agent=AgentRole.SUPERVISOR.value)

        await self._emit(
            state["run_id"],
            "supervisor.routed",
            {
                "next_role": decision.next_role,
                "active_task_id": decision.active_task_id,
                "rationale": decision.rationale,
            },
            agent_role=AgentRole.SUPERVISOR,
            task_id=decision.active_task_id,
        )
        return {
            "tasks": tasks,
            "active_task_id": decision.active_task_id,
            "next_role": decision.next_role,
        }

    async def _execute_dev_node(self, state: WorkflowState, role: AgentRole) -> dict[str, Any]:
        await self._assert_not_cancelled_and_within_budget(state)
        ctx = await self._get_or_restore_context(state)
        gateway = ToolGateway(ctx)

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(state["run_id"], current_agent=role.value)

        report = await self.agents.run_developer(role=role, state=dict(state), gateway=gateway)
        _, _, changed_files = await self.workspace_manager.get_diff_against_base(
            ctx.worktree_path, ctx.base_commit_sha
        )

        tasks = [dict(t) for t in (state.get("tasks") or [])]
        active_id = state.get("active_task_id")
        for t in tasks:
            if t["task_id"] == active_id:
                t["status"] = TaskStatus.COMPLETED.value
                t["result_summary"] = report.summary

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.upsert_tasks(state["run_id"], tasks)
            await repo.update_run(
                state["run_id"],
                changed_files=changed_files,
                budget_consumed=ctx.budget_ledger.model_dump(mode="json"),
            )

        return {
            "tasks": tasks,
            "changed_files": changed_files,
            "pending_repair_instructions": [],
            "tool_result_refs": list(ctx.collected_tool_refs),
            "budget_consumed": ctx.budget_ledger.model_dump(mode="json"),
        }

    async def _node_backend_dev(self, state: WorkflowState) -> dict[str, Any]:
        return await self._execute_dev_node(state, AgentRole.BACKEND_DEV)

    async def _node_frontend_dev(self, state: WorkflowState) -> dict[str, Any]:
        return await self._execute_dev_node(state, AgentRole.FRONTEND_DEV)

    async def _node_qa_engineer(self, state: WorkflowState) -> dict[str, Any]:
        await self._assert_not_cancelled_and_within_budget(state)
        ctx = await self._get_or_restore_context(state)
        gateway = ToolGateway(ctx)

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(state["run_id"], current_agent=AgentRole.QA_ENGINEER.value)

        report = await self.agents.run_qa_engineer(dict(state), gateway)
        _, _, changed_files = await self.workspace_manager.get_diff_against_base(
            ctx.worktree_path, ctx.base_commit_sha
        )
        rep_dict = report.model_dump(mode="json")

        tasks = [dict(t) for t in (state.get("tasks") or [])]
        for t in tasks:
            if t.get("assigned_role") == "qa_engineer":
                t["status"] = TaskStatus.COMPLETED.value if report.passed else TaskStatus.FAILED.value

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.upsert_tasks(state["run_id"], tasks)
            await repo.update_run(
                state["run_id"],
                test_report_json=rep_dict,
                changed_files=changed_files,
                budget_consumed=ctx.budget_ledger.model_dump(mode="json"),
            )

        await self._emit(
            state["run_id"],
            "qa.completed",
            {
                "passed": report.passed,
                "passed_tests": report.passed_tests,
                "failed_tests": report.failed_tests,
                "artifact_refs": report.artifact_refs,
            },
            agent_role=AgentRole.QA_ENGINEER,
        )
        return {
            "tasks": tasks,
            "test_report": rep_dict,
            "test_report_ref": report.artifact_refs[-1] if report.artifact_refs else "",
            "changed_files": changed_files,
            "budget_consumed": ctx.budget_ledger.model_dump(mode="json"),
        }

    async def _node_code_reviewer(self, state: WorkflowState) -> dict[str, Any]:
        await self._assert_not_cancelled_and_within_budget(state)
        ctx = await self._get_or_restore_context(state)
        gateway = ToolGateway(ctx)

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(state["run_id"], current_agent=AgentRole.CODE_REVIEWER.value)

        review = await self.agents.run_code_reviewer(dict(state), gateway)
        rev_dict = review.model_dump(mode="json")

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(
                state["run_id"],
                review_report_json=rev_dict,
                budget_consumed=ctx.budget_ledger.model_dump(mode="json"),
            )

        await self._emit(
            state["run_id"],
            "review.completed",
            {
                "verdict": review.verdict,
                "finding_count": len(review.findings),
                "blocking_count": sum(1 for f in review.findings if f.severity == "blocking"),
            },
            agent_role=AgentRole.CODE_REVIEWER,
        )
        return {
            "review_report": rev_dict,
            "budget_consumed": ctx.budget_ledger.model_dump(mode="json"),
        }

    async def _node_analyze_failures(self, state: WorkflowState) -> dict[str, Any]:
        ctx = await self._get_or_restore_context(state)
        retries = dict(state.get("retry_counts") or {})
        repair_count = int(retries.get("repair", 0)) + 1
        retries["repair"] = repair_count
        ctx.budget_ledger.repair_attempts = repair_count

        instructions: list[str] = list(state.get("pending_repair_instructions") or [])
        target_role = "backend_dev"

        test_rep = state.get("test_report") or {}
        if test_rep and not test_rep.get("passed", True):
            instructions.extend(test_rep.get("failure_summaries") or [])
            instructions.extend(test_rep.get("repair_recommendations") or [])
            if any("frontend" in s.lower() or ".tsx" in s.lower() for s in instructions):
                target_role = "frontend_dev"

        rev_rep = state.get("review_report") or {}
        if rev_rep.get("verdict") == "changes_requested":
            for finding in rev_rep.get("findings") or []:
                if finding.get("severity") == "blocking":
                    path = finding.get("path", "")
                    instructions.append(
                        f"[{finding.get('category')}] {path}: {finding.get('message')} -> {finding.get('suggested_fix')}"
                    )
                    if path.startswith("frontend/") or path.endswith((".ts", ".tsx")):
                        target_role = "frontend_dev"

        if not instructions:
            instructions.append("Resolve failing QA checks or review findings.")

        exhausted = repair_count > ctx.budget_config.max_repair_attempts
        reason = (
            f"Repair attempts exhausted ({repair_count - 1}/{ctx.budget_config.max_repair_attempts}): "
            + "; ".join(instructions[:3])
            if exhausted
            else ""
        )

        await self._emit(
            state["run_id"],
            "repair.scheduled" if not exhausted else "repair.exhausted",
            {
                "attempt": repair_count,
                "max_repair_attempts": ctx.budget_config.max_repair_attempts,
                "target_role": target_role,
                "instructions": instructions[:5],
            },
            agent_role=AgentRole.SUPERVISOR,
        )

        return {
            "retry_counts": retries,
            "pending_repair_instructions": instructions,
            "repair_target_role": target_role,
            "failure_reason": reason,
            "budget_consumed": ctx.budget_ledger.model_dump(mode="json"),
        }

    async def _node_devops_prepare(self, state: WorkflowState) -> dict[str, Any]:
        await self._assert_not_cancelled_and_within_budget(state)
        ctx = await self._get_or_restore_context(state)
        gateway = ToolGateway(ctx)

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(state["run_id"], current_agent=AgentRole.DEVOPS.value)

        draft = await self.agents.run_devops_prepare(dict(state), gateway)
        draft_dict = draft.model_dump(mode="json")

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(
                state["run_id"],
                head_branch=draft.head_branch,
                head_commit_sha=draft.head_commit_sha,
                changed_files=draft.changed_files,
                pr_draft_json=draft_dict,
                budget_consumed=ctx.budget_ledger.model_dump(mode="json"),
            )

        return {
            "pr_draft": draft_dict,
            "head_branch": draft.head_branch,
            "head_commit_sha": draft.head_commit_sha,
            "changed_files": draft.changed_files,
            "approval_request_id": ctx.active_approval_id or "",
            "approved_diff_hash": draft.diff_sha256,
            "budget_consumed": ctx.budget_ledger.model_dump(mode="json"),
        }

    async def _node_human_approval_interrupt(self, state: WorkflowState) -> dict[str, Any]:
        run_id = state["run_id"]
        approval_id = state.get("approval_request_id", "")
        draft = state.get("pr_draft") or {}

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(run_id, status=RunStatus.AWAITING_APPROVAL.value)

        await self._emit(
            run_id,
            "run.awaiting_approval",
            {
                "approval_id": approval_id,
                "head_branch": draft.get("head_branch"),
                "head_commit_sha": draft.get("head_commit_sha"),
                "diff_sha256": draft.get("diff_sha256"),
                "changed_files": draft.get("changed_files", []),
            },
            agent_role=AgentRole.DEVOPS,
        )

        # Durable LangGraph HITL interrupt before ANY external push/PR!
        decision_raw = interrupt(
            {
                "type": "human_approval_required",
                "approval_id": approval_id,
                "pr_draft": draft,
            }
        )
        decision = (
            decision_raw
            if isinstance(decision_raw, dict)
            else {"action": str(decision_raw)}
        )
        action = str(decision.get("action", "reject")).lower()
        reviewer_note = str(decision.get("note", ""))

        ctx = await self._get_or_restore_context(state)
        _, live_diff_sha, _ = await self.workspace_manager.get_diff_against_base(
            ctx.worktree_path, ctx.base_commit_sha
        )

        if action == "approve" and live_diff_sha != state.get("approved_diff_hash"):
            async with self.db.session() as session:
                repo = DevSquadRepository(session, self.redactor)
                await repo.invalidate_approvals_if_diff_changed(run_id, live_diff_sha)
            await self._emit(
                run_id,
                "approval.invalidated_by_diff_change",
                {"expected": state.get("approved_diff_hash"), "actual": live_diff_sha},
                agent_role=AgentRole.DEVOPS,
            )
            return {"approval_decision": {"action": "invalidated"}}

        if action == "request_changes":
            return {
                "approval_decision": {"action": "request_changes", "note": reviewer_note},
                "pending_repair_instructions": [
                    f"Human reviewer requested changes: {reviewer_note or 'Update implementation'}"
                ],
                "status": RunStatus.RUNNING.value,
            }

        return {
            "approval_decision": {
                "action": action,
                "remote": decision.get("remote", "origin"),
                "skip_remote_push": bool(decision.get("skip_remote_push", False)),
            },
            "status": RunStatus.PUBLISHING.value if action == "approve" else RunStatus.CANCELLED.value,
        }

    async def _node_devops_publish(self, state: WorkflowState) -> dict[str, Any]:
        run_id = state["run_id"]
        ctx = await self._get_or_restore_context(state)
        ctx.active_approval_id = state.get("approval_request_id") or ctx.active_approval_id
        gateway = ToolGateway(ctx)
        devops_tools = _define_all_tool_specs(gateway, AgentRole.DEVOPS)

        draft = state.get("pr_draft") or {}
        decision = state.get("approval_decision") or {}
        head_branch = draft["head_branch"]
        remote = str(decision.get("remote") or "origin")
        skip_push = bool(decision.get("skip_remote_push", False))

        pr_url: str | None = None
        if not skip_push and (ctx.is_remote_github or remote != "origin"):
            raw_push = await devops_tools["push_branch"].ainvoke(
                {"head_branch": head_branch, "remote": remote}
            )
            push_env = _parse_gateway_output(raw_push)
            if push_env.get("status") != "success":
                err = push_env.get("error") or {}
                raise DevSquadError(
                    f"Approved branch push failed: {err.get('message', 'unknown')}",
                    code=err.get("code", "push_failed"),
                )

        if ctx.is_remote_github and not skip_push:
            raw_pr = await devops_tools["create_pull_request"].ainvoke(
                {
                    "title": draft["title"],
                    "body_markdown": draft["body_markdown"],
                    "head_branch": head_branch,
                }
            )
            pr_env = _parse_gateway_output(raw_pr)
            if pr_env.get("status") != "success":
                err = pr_env.get("error") or {}
                raise DevSquadError(
                    f"GitHub PR creation failed: {err.get('message', 'unknown')}",
                    code=err.get("code", "pr_failed"),
                )
            pr_url = pr_env.get("data", {}).get("html_url")

        # Promote approved commit into local project's main branch & working tree!
        await self.workspace_manager.sync_worktree_to_main_repo(
            worktree_path=ctx.worktree_path,
            project_id=ctx.project_id,
            repo_url_or_path=ctx.repo_url_or_path,
            base_branch=ctx.base_branch,
        )

        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(
                run_id,
                status=RunStatus.COMPLETED.value,
                pull_request_url=pr_url,
                current_agent=None,
                budget_consumed=ctx.budget_ledger.model_dump(mode="json"),
            )

        await self._emit(
            run_id,
            "run.completed",
            {
                "head_branch": head_branch,
                "head_commit_sha": draft.get("head_commit_sha"),
                "pull_request_url": pr_url,
            },
            agent_role=AgentRole.DEVOPS,
        )
        self._runtime_contexts.pop(run_id, None)
        return {
            "status": RunStatus.COMPLETED.value,
            "pull_request_url": pr_url or "",
        }

    async def _node_terminal_failed(self, state: WorkflowState) -> dict[str, Any]:
        run_id = state["run_id"]
        reason = state.get("failure_reason") or "Workflow stopped due to unrecoverable failure or budget limit."
        status = (
            RunStatus.BLOCKED.value
            if "budget" in reason.lower() or "exceeded" in reason.lower()
            else RunStatus.FAILED.value
        )
        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(
                run_id, status=status, failure_reason=reason, current_agent=None
            )
        await self._emit(run_id, "run.failed", {"status": status, "reason": reason})
        self._runtime_contexts.pop(run_id, None)
        return {"status": status, "failure_reason": reason}

    async def _node_terminal_cancelled(self, state: WorkflowState) -> dict[str, Any]:
        run_id = state["run_id"]
        async with self.db.session() as session:
            repo = DevSquadRepository(session, self.redactor)
            await repo.update_run(
                run_id,
                status=RunStatus.CANCELLED.value,
                failure_reason="Rejected or cancelled by human reviewer; local patch/diff preserved.",
                current_agent=None,
            )
        await self._emit(
            run_id,
            "run.cancelled",
            {"note": "Human rejected external publish; local commit & diff artifact retained."},
        )
        self._runtime_contexts.pop(run_id, None)
        return {"status": RunStatus.CANCELLED.value}

    # --- Conditional Routers ---

    @staticmethod
    def _route_after_po(state: WorkflowState) -> str:
        if state.get("pending_questions"):
            return "clarify"
        return "architect"

    @staticmethod
    def _route_from_supervisor(state: WorkflowState) -> str:
        nxt = state.get("next_role", "qa_engineer")
        if nxt in {"backend_dev", "frontend_dev", "qa_engineer", "blocked"}:
            return nxt
        return "qa_engineer"

    @staticmethod
    def _route_after_qa(state: WorkflowState) -> str:
        rep = state.get("test_report") or {}
        return "passed" if rep.get("passed") else "failed"

    @staticmethod
    def _route_after_reviewer(state: WorkflowState) -> str:
        rev = state.get("review_report") or {}
        return "approved" if rev.get("verdict") == "approved" else "changes_requested"

    def _route_after_failure_analysis(self, state: WorkflowState) -> str:
        retries = int((state.get("retry_counts") or {}).get("repair", 0))
        max_repairs = int((state.get("budget") or {}).get("max_repair_attempts", self.settings.max_repair_attempts))
        return "retry" if retries <= max_repairs else "exhausted"

    @staticmethod
    def _route_after_human_approval(state: WorkflowState) -> str:
        action = str((state.get("approval_decision") or {}).get("action", "reject")).lower()
        if action == "approve":
            return "publish"
        if action == "request_changes":
            return "request_changes"
        if action == "invalidated":
            return "invalidated"
        return "rejected"

    # --- High-level Run & Resume Entrypoints ---

    async def execute_or_resume(
        self,
        *,
        run_id: str,
        thread_id: str,
        initial_state: WorkflowState | None = None,
        resume_value: Any = None,
    ) -> dict[str, Any]:
        """Execute a new workflow run or resume an interrupted/checkpointed thread."""
        self._runtime_contexts.pop(run_id, None)
        config: RunnableConfig = {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": 80,
        }

        try:
            async with open_checkpointer(self.settings.checkpoint_database_url) as saver:
                compiled = self.build_state_graph().compile(checkpointer=saver)
                if resume_value is not None:
                    payload_in: Any = Command(resume=resume_value)
                elif initial_state is not None:
                    payload_in = initial_state
                else:
                    # Crash-recovery resume from latest persisted checkpoint
                    payload_in = None

                result = await compiled.ainvoke(payload_in, config=config)
                return dict(result) if isinstance(result, dict) else {}
        except RunCancelledError as exc:
            async with self.db.session() as session:
                repo = DevSquadRepository(session, self.redactor)
                await repo.update_run(
                    run_id, status=RunStatus.CANCELLED.value, failure_reason=str(exc)
                )
            await self._emit(run_id, "run.cancelled", {"reason": str(exc)})
            return {"status": RunStatus.CANCELLED.value}
        except BudgetExhaustedError as exc:
            async with self.db.session() as session:
                repo = DevSquadRepository(session, self.redactor)
                await repo.update_run(
                    run_id, status=RunStatus.BLOCKED.value, failure_reason=str(exc)
                )
            await self._emit(run_id, "run.blocked", {"reason": str(exc)})
            return {"status": RunStatus.BLOCKED.value}
        except Exception as exc:
            safe_err = self.redactor.redact_text(str(exc))
            async with self.db.session() as session:
                repo = DevSquadRepository(session, self.redactor)
                await repo.update_run(
                    run_id, status=RunStatus.FAILED.value, failure_reason=safe_err
                )
            await self._emit(run_id, "run.failed", {"reason": safe_err})
            return {"status": RunStatus.FAILED.value, "error": safe_err}


def _parse_gateway_output(raw: str) -> dict[str, Any]:
    if raw.startswith("<untrusted_tool_output"):
        body = raw.split("\n", 1)[1].rsplit("\n</untrusted_tool_output>", 1)[0]
        return json.loads(body)
    return json.loads(raw)
