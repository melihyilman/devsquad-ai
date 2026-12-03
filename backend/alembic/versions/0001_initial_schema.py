"""Initial DevSquad AI persistence schema.

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-03 00:15:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("repo_url_or_path", sa.String(1024), nullable=False),
        sa.Column("is_remote_github", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("github_repo_full_name", sa.String(255), nullable=True),
        sa.Column("default_branch", sa.String(120), nullable=False, server_default="main"),
        sa.Column("owner_id", sa.String(120), nullable=False, server_default="local-operator"),
        sa.Column("execution_profiles", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_projects_owner_id", "projects", ["owner_id"])

    op.create_table(
        "index_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision_id", sa.String(120), nullable=False),
        sa.Column("qdrant_collection", sa.String(200), nullable=False),
        sa.Column("embedding_provider", sa.String(80), nullable=False),
        sa.Column("embedding_model", sa.String(160), nullable=False),
        sa.Column("embedding_dimension", sa.Integer(), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("file_hashes", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_index_revisions_project_id", "index_revisions", ["project_id"])
    op.create_index("ix_index_revisions_revision_id", "index_revisions", ["revision_id"])

    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("thread_id", sa.String(100), nullable=False, unique=True),
        sa.Column("feature_request", sa.Text(), nullable=False),
        sa.Column("issue_number", sa.Integer(), nullable=True),
        sa.Column("base_branch", sa.String(120), nullable=False),
        sa.Column("head_branch", sa.String(160), nullable=True),
        sa.Column("base_commit_sha", sa.String(80), nullable=True),
        sa.Column("head_commit_sha", sa.String(80), nullable=True),
        sa.Column("worktree_path", sa.String(1024), nullable=True),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("current_agent", sa.String(60), nullable=True),
        sa.Column("requirements_json", sa.JSON(), nullable=True),
        sa.Column("technical_design_json", sa.JSON(), nullable=True),
        sa.Column("test_report_json", sa.JSON(), nullable=True),
        sa.Column("review_report_json", sa.JSON(), nullable=True),
        sa.Column("pr_draft_json", sa.JSON(), nullable=True),
        sa.Column("retrieval_evidence_json", sa.JSON(), nullable=False),
        sa.Column("changed_files", sa.JSON(), nullable=False),
        sa.Column("pending_questions", sa.JSON(), nullable=False),
        sa.Column("budget_config", sa.JSON(), nullable=False),
        sa.Column("budget_consumed", sa.JSON(), nullable=False),
        sa.Column("pull_request_url", sa.String(1024), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("owner_id", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_workflow_runs_project_id", "workflow_runs", ["project_id"])
    op.create_index("ix_workflow_runs_status", "workflow_runs", ["status"])
    op.create_index("ix_workflow_runs_owner_id", "workflow_runs", ["owner_id"])

    op.create_table(
        "agent_tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_key", sa.String(80), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("assigned_role", sa.String(60), nullable=False),
        sa.Column("depends_on", sa.JSON(), nullable=False),
        sa.Column("target_paths", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agent_tasks_run_id", "agent_tasks", ["run_id"])

    op.create_table(
        "run_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sequence_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("agent_role", sa.String(60), nullable=True),
        sa.Column("task_id", sa.String(80), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "sequence_id", name="uq_run_event_seq"),
    )
    op.create_index("ix_run_events_run_seq", "run_events", ["run_id", "sequence_id"])

    op.create_table(
        "artifacts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(60), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("storage_path", sa.String(1024), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_artifacts_run_id", "artifacts", ["run_id"])

    op.create_table(
        "approval_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_repo", sa.String(512), nullable=False),
        sa.Column("base_branch", sa.String(120), nullable=False),
        sa.Column("head_branch", sa.String(160), nullable=False),
        sa.Column("head_commit_sha", sa.String(80), nullable=False),
        sa.Column("diff_sha256", sa.String(64), nullable=False),
        sa.Column("pr_title", sa.String(300), nullable=False),
        sa.Column("pr_body_markdown", sa.Text(), nullable=False),
        sa.Column("changed_files", sa.JSON(), nullable=False),
        sa.Column("requested_actions", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("decided_by", sa.String(120), nullable=True),
        sa.Column("reviewer_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_approval_requests_run_id", "approval_requests", ["run_id"])
    op.create_index("ix_approval_requests_status", "approval_requests", ["status"])

    op.create_table(
        "usage_ledger",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_role", sa.String(60), nullable=False),
        sa.Column("provider", sa.String(60), nullable=False),
        sa.Column("model_name", sa.String(120), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_usage_ledger_run_id", "usage_ledger", ["run_id"])

    op.create_table(
        "idempotency_records",
        sa.Column("idempotency_key", sa.String(128), primary_key=True),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("operation", sa.String(80), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_idempotency_records_run_id", "idempotency_records", ["run_id"])


def downgrade() -> None:
    op.drop_table("idempotency_records")
    op.drop_table("usage_ledger")
    op.drop_table("approval_requests")
    op.drop_table("artifacts")
    op.drop_table("run_events")
    op.drop_table("agent_tasks")
    op.drop_table("workflow_runs")
    op.drop_table("index_revisions")
    op.drop_table("projects")
