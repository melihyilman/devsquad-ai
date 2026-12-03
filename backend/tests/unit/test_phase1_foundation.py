"""Unit & persistence tests for Phase 1 foundation, domain contracts, redaction, and Alembic."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.domain.contracts import (
    BudgetConfig,
    BudgetLedger,
    CodeCitation,
    ReviewFinding,
    ReviewReport,
)
from app.domain.enums import ApprovalStatus, RunStatus
from app.observability.redaction import SecretRedactor
from app.persistence.db import DatabaseManager
from app.persistence.repositories import DevSquadRepository


def test_secret_redaction_scrubs_tokens_and_nested_keys() -> None:
    redactor = SecretRedactor(explicit_secrets=["my-super-custom-token-9999"])
    payload = {
        "message": "Pushing with ghp_1234567890abcdefghijklmnopqrstuvwx and sk-proj-1234567890abcdefghijklmnop",
        "custom": "Token is my-super-custom-token-9999",
        "github_token": "plain-secret-value",
        "nested": [{"Authorization": "Bearer secret-jwt-value"}],
    }
    cleaned = redactor.redact_obj(payload)
    assert "ghp_" not in cleaned["message"]
    assert "sk-proj-" not in cleaned["message"]
    assert "my-super-custom-token-9999" not in cleaned["custom"]
    assert cleaned["github_token"] == "[REDACTED]"
    assert cleaned["nested"][0]["Authorization"] == "[REDACTED]"


def test_review_report_blocks_approval_when_blocking_finding_exists() -> None:
    report = ReviewReport(
        verdict="approved",
        summary="Looks good except SQL injection",
        findings=[
            ReviewFinding(
                severity="blocking",
                category="security",
                path="app/checkout.py",
                line=42,
                message="Raw SQL interpolation",
                suggested_fix="Use parameterized SQLAlchemy query",
            )
        ],
    )
    assert report.verdict == "changes_requested"


def test_code_citation_normalizes_inverted_lines() -> None:
    citation = CodeCitation(
        path="app/main.py", line_start=30, line_end=10, revision_id="abc123", rationale="Entry"
    )
    assert citation.line_end == 30


@pytest.mark.asyncio
async def test_persistence_lifecycle_and_diff_approval_invalidation(tmp_path: Path) -> None:
    db_file = tmp_path / "test_devsquad.db"
    db = DatabaseManager(f"sqlite+aiosqlite:///{db_file}")
    await db.create_all()

    redactor = SecretRedactor()
    async with db.session() as session:
        repo = DevSquadRepository(session, redactor)
        project = await repo.create_project(
            name="demo-ecommerce",
            repo_url_or_path="/tmp/demo-ecommerce",
            default_branch="main",
        )
        run = await repo.create_run(
            project_id=project.id,
            thread_id="thread-001",
            feature_request="Add percentage coupons",
            base_branch="main",
            budget_config=BudgetConfig().model_dump(),
            budget_consumed=BudgetLedger().model_dump(),
        )

        # Monotonic SSE events with secret scrubbing
        ev1 = await repo.append_event(
            run_id=run.id,
            event_type="run.started",
            payload={"note": "key=sk-1234567890abcdefghijklmnop"},
        )
        ev2 = await repo.append_event(
            run_id=run.id,
            event_type="agent.completed",
            agent_role="product_owner",
            payload={"summary": "Requirements extracted"},
        )
        assert ev1.sequence_id == 1
        assert "sk-123456" not in ev1.payload["note"]
        assert ev2.sequence_id == 2

        replay = await repo.list_events_after(run.id, after_sequence_id=1)
        assert len(replay) == 1
        assert replay[0].event_type == "agent.completed"

        # Approval diff-hash invalidation safety (Section 6.1 & 11)
        approval = await repo.create_approval_request(
            run_id=run.id,
            target_repo="owner/demo-ecommerce",
            base_branch="main",
            head_branch="devsquad/run-001",
            head_commit_sha="sha_v1",
            diff_sha256="hash_v1",
            pr_title="feat: add coupons",
            pr_body_markdown="Evidence attached",
            changed_files=["app/coupons.py"],
            requested_actions=["push_branch", "create_pull_request"],
        )
        await repo.decide_approval(
            approval.id, status=ApprovalStatus.APPROVED, decided_by="melih"
        )

        # Simulate diff changing after approval -> must invalidate!
        invalidated_count = await repo.invalidate_approvals_if_diff_changed(
            run.id, current_diff_sha256="hash_v2_modified"
        )
        assert invalidated_count == 1
        updated_approval = await repo.get_approval(approval.id)
        assert updated_approval is not None
        assert updated_approval.status == ApprovalStatus.INVALIDATED.value

        await repo.update_run(run.id, status=RunStatus.COMPLETED.value)
        loaded_run = await repo.get_run(run.id)
        assert loaded_run is not None
        assert loaded_run.completed_at is not None

    await db.dispose()
