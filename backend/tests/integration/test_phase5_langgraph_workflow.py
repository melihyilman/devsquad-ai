"""End-to-end LangGraph integration tests: ambiguity interrupt, failed-test repair cycle, checkpoint restart, and HITL PR gate."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from app.config import Settings
from app.domain.contracts import (
    BudgetConfig,
    BudgetLedger,
    CodeCitation,
    ImplementationReport,
    PullRequestDraft,
    RequirementsSpec,
    ReviewReport,
    TaskSpec,
    TechnicalDesign,
    TestReport,
)
from app.domain.enums import AgentRole, ApprovalStatus, RunStatus
from app.integrations.llm_factory import LLMFactory
from app.orchestration.graph import DevSquadOrchestrator
from app.persistence.db import DatabaseManager
from app.persistence.repositories import DevSquadRepository
from app.retrieval.service import CodeRetrievalService
from app.tools.catalog import build_tools_for_role
from app.tools.gateway import ToolGateway


def _setup_discount_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "pricing.py").write_text(
        """def compute_final_price(subtotal: float) -> float:
    if subtotal < 0:
        raise ValueError("negative subtotal")
    return round(subtotal, 2)
""",
        encoding="utf-8",
    )
    (repo_dir / "tests").mkdir()
    (repo_dir / "tests" / "test_pricing.py").write_text(
        """from pricing import compute_final_price


def test_baseline_price():
    assert compute_final_price(100.0) == 100.0
""",
        encoding="utf-8",
    )


@pytest.mark.asyncio
async def test_langgraph_ambiguity_repair_loop_checkpoint_resume_and_hitl_approval(
    tmp_path: Path,
) -> None:
    src_repo = tmp_path / "allowed" / "shop"
    _setup_discount_repo(src_repo)
    bare_remote = tmp_path / "shop_remote.git"
    subprocess.run(["git", "init", "--bare", str(bare_remote)], check=True)

    db_path = tmp_path / "devsquad.db"
    ckpt_path = tmp_path / "checkpoints.sqlite"
    settings = Settings(
        llm_provider="fake_scripted",
        database_url=f"sqlite+aiosqlite:///{db_path}",
        checkpoint_database_url=f"sqlite:///{ckpt_path}",
        qdrant_url=":memory:",
        embedding_provider="deterministic_hash",
        workspace_root=tmp_path / "ws",
        artifact_root=tmp_path / "art",
        allowed_local_roots=str(tmp_path / "allowed"),
        sandbox_mode="local_restricted",
        max_repair_attempts=2,
    )

    dev_attempt = {"count": 0}

    async def scripted_agent(
        role: AgentRole, state: dict[str, Any], gateway: ToolGateway
    ) -> BaseModel:
        tools = {t.name: t for t in build_tools_for_role(gateway, role)}

        if role == AgentRole.PRODUCT_OWNER:
            clarifications = state.get("user_clarifications") or []
            return RequirementsSpec(
                summary="Add percentage discount parameter to compute_final_price",
                business_goal="Allow checkout percentage discounts capped at 50%",
                in_scope=["Update compute_final_price(subtotal, discount_pct=0.0)", "Cap discount_pct <= 50"],
                acceptance_criteria={
                    "AC1": "10% discount on 100.0 returns 90.0",
                    "AC2": "discount_pct > 50 raises ValueError",
                },
                tasks=[
                    TaskSpec(
                        task_id="t-back-1",
                        title="Add discount_pct validation and calculation",
                        assigned_role="backend_dev",
                        target_paths=["pricing.py"],
                        acceptance_criteria_ids=["AC1", "AC2"],
                    ),
                    TaskSpec(
                        task_id="t-qa-1",
                        title="Add positive and negative discount tests",
                        assigned_role="qa_engineer",
                        depends_on=["t-back-1"],
                    ),
                ],
                blocking_questions=(
                    ["What is the maximum allowed percentage discount?"]
                    if not clarifications
                    else []
                ),
            )

        if role == AgentRole.ARCHITECT:
            await tools["search_code"].ainvoke({"query": "compute_final_price subtotal"})
            await tools["read_file"].ainvoke({"path": "pricing.py"})
            return TechnicalDesign(
                architecture_summary="Extend compute_final_price in pricing.py with validated discount_pct.",
                citations=[
                    CodeCitation(
                        path="pricing.py",
                        line_start=1,
                        line_end=4,
                        revision_id=gateway.ctx.base_commit_sha,
                        symbol="compute_final_price",
                        rationale="Existing pricing entry point",
                    )
                ],
                backend_needed=True,
                frontend_needed=False,
                affected_files=["pricing.py", "tests/test_pricing.py"],
                implementation_steps=["Add discount_pct: float = 0.0 and validate 0 <= discount_pct <= 50"],
                test_strategy=["Test 10% discount and >50% ValueError"],
            )

        if role == AgentRole.BACKEND_DEV:
            dev_attempt["count"] += 1
            await tools["read_file"].ainvoke({"path": "pricing.py"})
            if dev_attempt["count"] == 1:
                # Deliberate bug on attempt 1: forgets >50% cap so QA catches it and triggers repair loop!
                buggy_code = (
                    "def compute_final_price(subtotal: float, discount_pct: float = 0.0) -> float:\n"
                    "    if subtotal < 0:\n"
                    '        raise ValueError("negative subtotal")\n'
                    "    return round(subtotal * (1.0 - discount_pct / 100.0), 2)\n"
                )
                await tools["write_file"].ainvoke({"path": "pricing.py", "content": buggy_code})
                return ImplementationReport(
                    role="backend_dev",
                    task_id="t-back-1",
                    summary="Added initial discount_pct formula",
                    modified_files=["pricing.py"],
                )
            else:
                # Attempt 2 (repair cycle): fixes validation cap <= 50!
                fixed_code = (
                    "def compute_final_price(subtotal: float, discount_pct: float = 0.0) -> float:\n"
                    "    if subtotal < 0:\n"
                    '        raise ValueError("negative subtotal")\n'
                    "    if discount_pct < 0 or discount_pct > 50:\n"
                    '        raise ValueError("discount_pct must be between 0 and 50")\n'
                    "    return round(subtotal * (1.0 - discount_pct / 100.0), 2)\n"
                )
                await tools["write_file"].ainvoke({"path": "pricing.py", "content": fixed_code})
                return ImplementationReport(
                    role="backend_dev",
                    task_id="repair-cycle",
                    summary="Fixed 0..50 discount_pct validation cap",
                    modified_files=["pricing.py"],
                )

        if role == AgentRole.QA_ENGINEER:
            await tools["read_file"].ainvoke({"path": "tests/test_pricing.py"})
            qa_test_code = (
                "import pytest\n"
                "from pricing import compute_final_price\n\n"
                "def test_baseline_price():\n"
                "    assert compute_final_price(100.0) == 100.0\n\n"
                "def test_ten_percent_discount():\n"
                "    assert compute_final_price(100.0, 10.0) == 90.0\n\n"
                "def test_excessive_discount_rejected():\n"
                "    with pytest.raises(ValueError):\n"
                "        compute_final_price(100.0, 75.0)\n"
            )
            await tools["write_file"].ainvoke({"path": "tests/test_pricing.py", "content": qa_test_code})
            await tools["run_tests"].ainvoke({"profile_name": "python_pytest", "extra_args": []})
            # Note: Even if LLM optimistically returned passed=True on attempt 1, ground-truth check overrides it!
            return TestReport(
                passed=True,
                total_tests=3,
                passed_tests=3,
                failed_tests=0,
                executed_profiles=["python_pytest"],
                authored_test_files=["tests/test_pricing.py"],
            )

        if role == AgentRole.CODE_REVIEWER:
            await tools["get_git_diff"].ainvoke({})
            return ReviewReport(
                verdict="approved",
                summary="Discount logic, bounds check, and unit tests meet AC1 and AC2.",
                requirement_coverage={"AC1": True, "AC2": True},
                findings=[],
            )

        if role == AgentRole.DEVOPS:
            return PullRequestDraft(
                title="feat: support capped percentage discounts in pricing",
                body_markdown="Implements AC1 and AC2 with full pytest verification.",
                base_branch="main",
                head_branch="devsquad/discount-feature",
                head_commit_sha="",
                diff_sha256="",
                test_evidence_summary="3 passed in python_pytest",
                review_verdict="approved",
            )

        raise AssertionError(f"Unexpected role {role}")

    db = DatabaseManager(settings.database_url)
    await db.create_all()
    rag = CodeRetrievalService(settings)
    llm_factory = LLMFactory(settings, scripted_handler=scripted_agent)
    orchestrator = DevSquadOrchestrator(
        settings=settings, db=db, retrieval_service=rag, llm_factory=llm_factory
    )

    async with db.session() as session:
        repo = DevSquadRepository(session)
        project = await repo.create_project(name="shop", repo_url_or_path=str(src_repo))
        run = await repo.create_run(
            project_id=project.id,
            thread_id="thread-e2e-1",
            feature_request="Add percentage discount support to pricing.",
            base_branch="main",
            budget_config=BudgetConfig(max_repair_attempts=2).model_dump(),
            budget_consumed=BudgetLedger().model_dump(),
        )
        run_id = run.id
        project_id = project.id

    # Step 1: Start workflow -> pauses at Product Owner clarification interrupt (`awaiting_input`)!
    await orchestrator.execute_or_resume(
        run_id=run_id,
        thread_id="thread-e2e-1",
        initial_state={
            "run_id": run_id,
            "project_id": project_id,
            "feature_request": "Add percentage discount support to pricing.",
            "budget": BudgetConfig(max_repair_attempts=2).model_dump(),
            "budget_consumed": BudgetLedger().model_dump(),
        },
    )
    async with db.session() as session:
        run_after_po = await DevSquadRepository(session).get_run(run_id)
        assert run_after_po is not None
        assert run_after_po.status == RunStatus.AWAITING_INPUT.value
        assert len(run_after_po.pending_questions) == 1

    # Step 2: Provide user clarification -> runs Architect -> Dev(buggy) -> QA(fails!) -> Repair -> Dev(fixed) -> QA(passes!) -> Reviewer -> DevOps -> pauses at `awaiting_approval`!
    await orchestrator.execute_or_resume(
        run_id=run_id,
        thread_id="thread-e2e-1",
        resume_value="Cap discounts at 50%.",
    )
    assert dev_attempt["count"] == 2  # Proves failed test triggered automatic repair loop!

    async with db.session() as session:
        repo = DevSquadRepository(session)
        run_at_approval = await repo.get_run(run_id)
        assert run_at_approval is not None
        assert run_at_approval.status == RunStatus.AWAITING_APPROVAL.value
        approvals = await repo.list_approvals(run_id)
        assert len(approvals) == 1
        approval_id = approvals[0].id
        await repo.decide_approval(
            approval_id, status=ApprovalStatus.APPROVED, decided_by="melih"
        )

    # Step 3: Simulate worker restart by instantiating a brand-new DevSquadOrchestrator reading from SQLite checkpointer!
    orchestrator_restarted = DevSquadOrchestrator(
        settings=settings, db=db, retrieval_service=rag, llm_factory=llm_factory
    )
    await orchestrator_restarted.execute_or_resume(
        run_id=run_id,
        thread_id="thread-e2e-1",
        resume_value={"action": "approve", "remote": str(bare_remote)},
    )

    async with db.session() as session:
        repo = DevSquadRepository(session)
        final_run = await repo.get_run(run_id)
        assert final_run is not None
        assert final_run.status == RunStatus.COMPLETED.value
        events = await repo.list_events_after(run_id, 0)
        event_types = [e.event_type for e in events]
        assert "run.awaiting_input" in event_types
        assert "repair.scheduled" in event_types
        assert "run.awaiting_approval" in event_types
        assert "run.completed" in event_types

    # Verify branch was actually pushed to bare_remote!
    branches_out = subprocess.check_output(
        ["git", "--git-dir", str(bare_remote), "branch", "--list"], text=True
    )
    assert "devsquad/discount-feature" in branches_out

    await rag.close()
    await db.dispose()
