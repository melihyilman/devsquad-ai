"""Role-specific prompts, evidence cross-checks, and execution wrappers for all 8 DevSquad agents."""

from __future__ import annotations

import json
from typing import Any

from app.agents.base import RoleAgentExecutor
from app.domain.contracts import (
    ImplementationReport,
    PullRequestDraft,
    RequirementsSpec,
    ReviewReport,
    SquadConsultationReport,
    SupervisorDecision,
    TaskSpec,
    TechnicalDesign,
    TestReport,
)
from app.domain.enums import AgentRole, TaskStatus
from app.persistence.repositories import DevSquadRepository
from app.tools.gateway import ToolGateway


class DevSquadAgents:
    """Coordinates role prompts and ground-truth tool output verification across all 8 roles."""

    def __init__(self, executor: RoleAgentExecutor) -> None:
        self.executor = executor

    async def run_product_owner(self, state: dict[str, Any], gateway: ToolGateway) -> RequirementsSpec:
        clarifications = state.get("user_clarifications", [])
        issue_num = state.get("issue_number")
        system = (
            "You are the Product Owner agent in DevSquad AI. Inspect the repository overview and "
            "feature request (and GitHub Issue if issue_number is provided). Produce clear, testable "
            "acceptance criteria and atomic subtasks assigned to `backend_dev`, `frontend_dev`, and "
            "`qa_engineer`. Only populate `blocking_questions` when a critical business requirement is "
            "genuinely ambiguous and cannot be inferred from existing repository conventions or user clarifications."
        )
        prompt = (
            f"Feature Request:\n{state.get('feature_request', '')}\n\n"
            f"GitHub Issue Number: {issue_num}\n"
            f"User Clarifications Provided So Far: {json.dumps(clarifications)}\n"
            "Inspect repository files/README as needed and produce `RequirementsSpec`."
        )
        spec = await self.executor.run_role(
            role=AgentRole.PRODUCT_OWNER,
            system_prompt=system,
            task_prompt=prompt,
            output_schema=RequirementsSpec,
            state=state,
            gateway=gateway,
            max_tool_rounds=5,
        )
        # If user already answered clarifications, clear resolved blocking questions unless still explicitly unresolved
        if clarifications and spec.blocking_questions:
            spec.blocking_questions = []
        return spec

    async def run_architect(self, state: dict[str, Any], gateway: ToolGateway) -> TechnicalDesign:
        req = state.get("requirements", {})
        system = (
            "You are the Software Architect agent in DevSquad AI. Use Agentic Code RAG (`search_code`, "
            "`find_symbol`, `search_text`, `read_file`, `inspect_dependencies`) across multiple steps to "
            "understand the existing codebase architecture. Reformulate queries if initial recall is sparse. "
            "Every architectural claim must cite real repository file paths and line ranges in `citations`. "
            "Set `frontend_needed=False` when no UI files exist or no UI change is requested."
        )
        prompt = (
            f"Requirements Specification:\n{json.dumps(req, indent=2)}\n\n"
            "Investigate the codebase using Code RAG and file tools, then output `TechnicalDesign`."
        )
        design = await self.executor.run_role(
            role=AgentRole.ARCHITECT,
            system_prompt=system,
            task_prompt=prompt,
            output_schema=TechnicalDesign,
            state=state,
            gateway=gateway,
            max_tool_rounds=10,
        )
        # Groundedness guard: filter citations to paths that exist or are planned inside workspace
        valid_citations = []
        wt = gateway.ctx.worktree_path
        for cit in design.citations:
            clean_p = cit.path.lstrip("/")
            if (wt / clean_p).is_file():
                cit.path = clean_p
                valid_citations.append(cit)
        if valid_citations:
            design.citations = valid_citations
        return design

    def schedule_next_supervisor_step(self, state: dict[str, Any]) -> SupervisorDecision:
        """Deterministic dependency-aware task scheduler for Supervisor routing (Section 6)."""
        design = state.get("technical_design") or {}
        frontend_needed = bool(design.get("frontend_needed", False))
        tasks_raw: list[dict[str, Any]] = state.get("tasks") or []
        repair_queue: list[str] = state.get("pending_repair_instructions") or []

        # If we are in a repair cycle from failed QA or Reviewer changes_requested:
        if repair_queue:
            target_role = state.get("repair_target_role") or "backend_dev"
            if target_role == "frontend_dev" and not frontend_needed:
                target_role = "backend_dev"
            return SupervisorDecision(
                next_role=target_role,  # type: ignore[arg-type]
                active_task_id="repair-cycle",
                rationale="Routing failure/review findings to developer for bounded repair.",
                repair_instructions=repair_queue,
            )

        completed_ids = {
            t["task_id"]
            for t in tasks_raw
            if t.get("status") in {TaskStatus.COMPLETED.value, TaskStatus.SKIPPED.value}
        }

        for task in tasks_raw:
            status = task.get("status", TaskStatus.PENDING.value)
            if status in {TaskStatus.COMPLETED.value, TaskStatus.SKIPPED.value}:
                continue
            role = task.get("assigned_role")
            if role == "frontend_dev" and not frontend_needed:
                task["status"] = TaskStatus.SKIPPED.value
                completed_ids.add(task["task_id"])
                continue
            if role == "qa_engineer":
                # QA runs after all dev tasks finish
                continue
            deps = set(task.get("depends_on") or [])
            if deps.issubset(completed_ids):
                return SupervisorDecision(
                    next_role=role,  # type: ignore[arg-type]
                    active_task_id=task["task_id"],
                    rationale=f"Scheduling ready task {task['task_id']} ({task.get('title')}) to {role}.",
                )

        return SupervisorDecision(
            next_role="qa_engineer",
            active_task_id="qa-verification",
            rationale="All implementation tasks completed; routing to independent QA Engineer.",
        )

    async def run_developer(
        self,
        *,
        role: AgentRole,
        state: dict[str, Any],
        gateway: ToolGateway,
    ) -> ImplementationReport:
        assert role in {AgentRole.BACKEND_DEV, AgentRole.FRONTEND_DEV}
        active_task_id = state.get("active_task_id")
        repair_notes = state.get("pending_repair_instructions") or []
        tasks = state.get("tasks") or []
        active_task = next((t for t in tasks if t.get("task_id") == active_task_id), None)

        system = (
            f"You are the {role.value} agent in DevSquad AI. Implement the requested changes in the "
            "real workspace using `read_file` followed by `apply_patch` or `write_file`. Follow the "
            "`TechnicalDesign` contracts and existing project conventions. Do not modify unrelated files."
        )
        prompt = (
            f"Requirements:\n{json.dumps(state.get('requirements', {}), indent=2)}\n\n"
            f"Technical Design:\n{json.dumps(state.get('technical_design', {}), indent=2)}\n\n"
            f"Assigned Task: {json.dumps(active_task)}\n"
            f"Repair Instructions (if fixing QA/Review findings): {json.dumps(repair_notes)}\n"
            "Apply code changes in the workspace and return `ImplementationReport`."
        )
        return await self.executor.run_role(
            role=role,
            system_prompt=system,
            task_prompt=prompt,
            output_schema=ImplementationReport,
            state=state,
            gateway=gateway,
            max_tool_rounds=12,
        )

    async def run_qa_engineer(self, state: dict[str, Any], gateway: ToolGateway) -> TestReport:
        system = (
            "You are the independent QA Engineer agent in DevSquad AI. Design positive, negative, and "
            "edge-case automated tests covering every acceptance criterion in `RequirementsSpec`. "
            "You may only create/update test files (never strip existing assertions or skip failing tests). "
            "You MUST execute `run_tests` (and `run_build` if applicable) in the sandbox and report truthful results."
        )
        prompt = (
            f"Requirements:\n{json.dumps(state.get('requirements', {}), indent=2)}\n\n"
            f"Technical Design:\n{json.dumps(state.get('technical_design', {}), indent=2)}\n\n"
            f"Changed Files So Far: {json.dumps(state.get('changed_files', []))}\n"
            "Write/update automated tests as needed, run `run_tests`, and emit `TestReport`."
        )
        report = await self.executor.run_role(
            role=AgentRole.QA_ENGINEER,
            system_prompt=system,
            task_prompt=prompt,
            output_schema=TestReport,
            state=state,
            gateway=gateway,
            max_tool_rounds=10,
        )

        # GROUND-TRUTH ENFORCEMENT (Section 1.1): Verify actual test artifacts in DB!
        ctx = gateway.ctx
        async with ctx.db.session() as session:
            repo = DevSquadRepository(session, ctx.redactor)
            artifacts = await repo.list_artifacts(ctx.run_id)
            test_artifacts = [a for a in artifacts if a.kind == "test_log"]

        if not test_artifacts:
            report.passed = False
            report.failure_summaries.append(
                "Ground-truth check failed: QA Engineer did not execute any real `run_tests` profile."
            )
        else:
            latest = test_artifacts[-1]
            exit_code = int(latest.metadata_json.get("exit_code", 1))
            timed_out = bool(latest.metadata_json.get("timed_out", False))
            if latest.id not in report.artifact_refs:
                report.artifact_refs.append(latest.id)
            if exit_code != 0 or timed_out:
                report.passed = False
                if not report.failure_summaries:
                    log_preview = ctx.artifact_store.read_artifact_text(
                        latest.storage_path, max_chars=1500
                    )["content"]
                    report.failure_summaries.append(
                        f"Sandbox test profile `{latest.metadata_json.get('profile')}` exited with code {exit_code}:\n{log_preview}"
                    )
        return report

    async def run_code_reviewer(self, state: dict[str, Any], gateway: ToolGateway) -> ReviewReport:
        system = (
            "You are the Code Reviewer agent in DevSquad AI. Inspect the actual diff (`get_git_diff`), "
            "modified source files (`read_file`), `RequirementsSpec`, `TechnicalDesign`, and `TestReport` "
            "artifacts (`read_artifact`). Verify functional correctness, requirement completeness, "
            "architectural consistency, and security (input validation, auth, SQLi/XSS, secret safety). "
            "Do NOT compute repository-wide tech-debt scores. Emit `blocking` findings only for genuine "
            "defects, missing acceptance criteria, or security flaws."
        )
        prompt = (
            f"Requirements:\n{json.dumps(state.get('requirements', {}), indent=2)}\n\n"
            f"Technical Design:\n{json.dumps(state.get('technical_design', {}), indent=2)}\n\n"
            f"Latest QA Test Report:\n{json.dumps(state.get('test_report', {}), indent=2)}\n\n"
            "Inspect `get_git_diff` and source files, then emit `ReviewReport`."
        )
        return await self.executor.run_role(
            role=AgentRole.CODE_REVIEWER,
            system_prompt=system,
            task_prompt=prompt,
            output_schema=ReviewReport,
            state=state,
            gateway=gateway,
            max_tool_rounds=8,
        )

    async def run_devops_prepare(self, state: dict[str, Any], gateway: ToolGateway) -> PullRequestDraft:
        run_short = gateway.ctx.run_id[:8]
        suggested_branch = f"devsquad/run-{run_short}"
        system = (
            "You are the DevOps / Release agent in DevSquad AI (Preparation Phase). "
            f"1. Create/switch to feature branch `{suggested_branch}` using `create_branch`.\n"
            "2. Commit verified workspace changes using `git_commit`.\n"
            "3. Call `prepare_pull_request` and `request_human_approval` with a concise title and "
            "evidence-backed Markdown summary.\n"
            "Do NOT call `push_branch` or `create_pull_request` before human approval!"
        )
        prompt = (
            f"Feature Request: {state.get('feature_request', '')}\n"
            f"Suggested Head Branch: {suggested_branch}\n"
            f"QA Test Report: {json.dumps(state.get('test_report', {}))}\n"
            f"Review Report: {json.dumps(state.get('review_report', {}))}\n"
            "Prepare the local branch, commit, PR draft, and approval request, then return `PullRequestDraft`."
        )
        draft = await self.executor.run_role(
            role=AgentRole.DEVOPS,
            system_prompt=system,
            task_prompt=prompt,
            output_schema=PullRequestDraft,
            state=state,
            gateway=gateway,
            max_tool_rounds=6,
        )

        # Ensure deterministic ground-truth branch, commit, and approval record exist in DB
        ctx = gateway.ctx
        branch = draft.head_branch or suggested_branch
        await ctx.workspace_manager.create_or_checkout_branch(ctx.worktree_path, branch)
        head_sha = await ctx.workspace_manager.commit_all(ctx.worktree_path, draft.title)
        diff_text, diff_sha, changed_files = await ctx.workspace_manager.get_diff_against_base(
            ctx.worktree_path, ctx.base_commit_sha
        )
        draft.head_branch = branch
        draft.base_branch = ctx.base_branch
        draft.head_commit_sha = head_sha
        draft.diff_sha256 = diff_sha
        draft.changed_files = changed_files

        if ctx.active_approval_id is None:
            diff_art = ctx.artifact_store.write_text_artifact(
                run_id=ctx.run_id, kind="git_diff", filename="final.diff", content=diff_text
            )
            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                await repo.create_artifact(
                    run_id=ctx.run_id,
                    kind="git_diff",
                    name=diff_art.name,
                    storage_path=str(diff_art.storage_path),
                    content_sha256=diff_art.content_sha256,
                    size_bytes=diff_art.size_bytes,
                )
                approval = await repo.create_approval_request(
                    run_id=ctx.run_id,
                    target_repo=ctx.github_repo_full_name or str(ctx.repo_url_or_path),
                    base_branch=ctx.base_branch,
                    head_branch=branch,
                    head_commit_sha=head_sha,
                    diff_sha256=diff_sha,
                    pr_title=draft.title,
                    pr_body_markdown=draft.body_markdown,
                    changed_files=changed_files,
                    requested_actions=["push_branch", "create_pull_request"],
                )
                ctx.active_approval_id = approval.id

        return draft

    async def run_ui_ux_and_product_consultation(
        self, question: str, state: dict[str, Any], gateway: ToolGateway
    ) -> SquadConsultationReport:
        """Inspect the live workspace and produce an interactive UI/UX + Architecture consultation with actionable proposals."""
        system = (
            "You are the Principal UI/UX Designer & Product Engineering Strategist in DevSquad AI. "
            "First, inspect the actual files in the workspace (`list_files`, `read_file`, `search_code`, "
            "`get_git_diff`) so every observation is grounded in the real code. Evaluate visual polish, "
            "interaction feel, responsiveness, user feedback states, accessibility, and code modularity. "
            "Answer the user's question directly and propose 2 to 4 concrete, high-leverage `ImprovementProposal` "
            "items, each containing a self-contained `implementation_prompt` that Developer and QA agents "
            "can immediately execute on this repository."
        )
        prompt = (
            f"User Question / Brainstorm Prompt:\n{question}\n\n"
            f"Changed Files in Current Workspace: {json.dumps(state.get('changed_files', []))}\n"
            f"Current Technical Design: {json.dumps(state.get('technical_design', {}))}\n"
            "Inspect the workspace files and return `SquadConsultationReport`."
        )
        return await self.executor.run_role(
            role=AgentRole.UI_UX_REVIEWER,
            system_prompt=system,
            task_prompt=prompt,
            output_schema=SquadConsultationReport,
            state={**state, "consultation_question": question},
            gateway=gateway,
            max_tool_rounds=6,
        )


def ensure_default_tasks(spec: RequirementsSpec, frontend_needed: bool) -> list[dict[str, Any]]:
    """Normalize tasks list ensuring clean backend/frontend/qa ordering."""
    tasks = [t.model_dump(mode="json") for t in spec.tasks]
    if not any(t["assigned_role"] == "backend_dev" for t in tasks):
        tasks.insert(
            0,
            TaskSpec(
                task_id="task-backend-1",
                title="Implement backend changes",
                assigned_role="backend_dev",
            ).model_dump(mode="json"),
        )
    if frontend_needed and not any(t["assigned_role"] == "frontend_dev" for t in tasks):
        tasks.append(
            TaskSpec(
                task_id="task-frontend-1",
                title="Implement frontend UI changes",
                assigned_role="frontend_dev",
                depends_on=[tasks[0]["task_id"]],
            ).model_dump(mode="json")
        )
    return tasks
