"""Typed LangGraph WorkflowState contract (Section 6.1) with compact reference storage."""

from __future__ import annotations

from typing import Any, TypedDict


class WorkflowState(TypedDict, total=False):
    """Serializable workflow state persisted across LangGraph checkpoints."""

    run_id: str
    project_id: str
    repository_id: str
    base_branch: str
    base_commit_sha: str
    workspace_id: str
    worktree_path: str
    current_revision: str
    feature_request: str
    issue_number: int | None
    user_clarifications: list[str]
    pending_questions: list[str]
    requirements: dict[str, Any]
    technical_design: dict[str, Any]
    tasks: list[dict[str, Any]]
    active_task_id: str | None
    next_role: str
    pending_repair_instructions: list[str]
    repair_target_role: str
    retrieval_evidence: list[dict[str, Any]]
    tool_result_refs: list[str]
    changed_files: list[str]
    baseline_test_report_ref: str
    test_report_ref: str
    test_report: dict[str, Any]
    review_report: dict[str, Any]
    pr_draft: dict[str, Any]
    retry_counts: dict[str, int]
    budget: dict[str, Any]
    budget_consumed: dict[str, Any]
    status: str
    approval_request_id: str
    approved_diff_hash: str
    approval_decision: dict[str, Any]
    pull_request_url: str
    head_commit_sha: str
    head_branch: str
    failure_reason: str
    error_refs: list[str]
