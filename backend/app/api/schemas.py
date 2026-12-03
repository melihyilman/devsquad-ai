"""Pydantic V2 OpenAPI request and response schemas for DevSquad AI REST endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain.contracts import BudgetConfig


class CreateProjectRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    repo_url_or_path: str = Field(default="", max_length=1024)
    create_from_scratch: bool = Field(
        default=False,
        description="When true, scaffolds a brand-new Git repository under managed projects/.",
    )
    default_branch: str = Field(default="main", min_length=1, max_length=120)
    github_repo_full_name: str | None = Field(default=None, max_length=255)
    execution_profiles: dict[str, Any] = Field(default_factory=dict)


class ProjectResponse(BaseModel):
    id: str
    name: str
    repo_url_or_path: str
    is_remote_github: bool
    github_repo_full_name: str | None
    default_branch: str
    owner_id: str
    execution_profiles: dict[str, Any]
    created_at: datetime


class IndexStatusResponse(BaseModel):
    id: str | None = None
    project_id: str
    revision_id: str | None = None
    qdrant_collection: str | None = None
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_dimension: int | None = None
    file_count: int = 0
    chunk_count: int = 0
    status: str = "not_indexed"
    error_message: str | None = None
    job_id: str | None = None
    completed_at: datetime | None = None


class CreateRunRequest(BaseModel):
    feature_request: str = Field(min_length=5, max_length=15000)
    base_branch: str | None = Field(default=None, max_length=120)
    issue_number: int | None = Field(default=None, ge=1)
    budget_overrides: PartialBudgetOverrides | None = None


class PartialBudgetOverrides(BaseModel):
    max_agent_iterations: int | None = Field(default=None, ge=1, le=200)
    max_tool_calls: int | None = Field(default=None, ge=1, le=500)
    max_repair_attempts: int | None = Field(default=None, ge=0, le=15)
    max_run_seconds: int | None = Field(default=None, ge=10, le=7200)
    max_run_tokens: int | None = Field(default=None, ge=1000)
    max_run_cost_usd: float | None = Field(default=None, ge=0.01)

    def apply_to(self, base: BudgetConfig) -> BudgetConfig:
        updates = {k: v for k, v in self.model_dump().items() if v is not None}
        return base.model_copy(update=updates)


CreateRunRequest.model_rebuild()


class TaskItemResponse(BaseModel):
    task_id: str
    title: str
    description: str
    assigned_role: str
    depends_on: list[str]
    target_paths: list[str]
    status: str
    result_summary: str | None = None


class ApprovalItemResponse(BaseModel):
    id: str
    target_repo: str
    base_branch: str
    head_branch: str
    head_commit_sha: str
    diff_sha256: str
    pr_title: str
    pr_body_markdown: str
    changed_files: list[str]
    requested_actions: list[str]
    status: str
    decided_by: str | None = None
    reviewer_note: str | None = None
    created_at: datetime
    decided_at: datetime | None = None


class RunDetailResponse(BaseModel):
    id: str
    project_id: str
    thread_id: str
    feature_request: str
    issue_number: int | None
    base_branch: str
    head_branch: str | None
    base_commit_sha: str | None
    head_commit_sha: str | None
    status: str
    current_agent: str | None
    pending_questions: list[str]
    requirements: dict[str, Any] | None
    technical_design: dict[str, Any] | None
    retrieval_evidence: list[dict[str, Any]]
    changed_files: list[str]
    test_report: dict[str, Any] | None
    review_report: dict[str, Any] | None
    pr_draft: dict[str, Any] | None
    tasks: list[TaskItemResponse]
    approvals: list[ApprovalItemResponse]
    budget_config: dict[str, Any]
    budget_consumed: dict[str, Any]
    pull_request_url: str | None
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class RunDiffResponse(BaseModel):
    run_id: str
    base_commit_sha: str | None
    head_commit_sha: str | None
    diff_sha256: str
    changed_files: list[str]
    diff: str


class ArtifactItemResponse(BaseModel):
    id: str
    run_id: str
    kind: str
    name: str
    content_sha256: str
    size_bytes: int
    metadata: dict[str, Any]
    created_at: datetime


class ClarificationInputRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=5000)


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["approve", "request_changes", "reject"]
    note: str | None = Field(default=None, max_length=2000)
    remote: str = Field(default="origin", max_length=512)
    skip_remote_push: bool = Field(
        default=False,
        description="When true on local demo repos without a remote origin, marks approved commit complete locally.",
    )


class LLMSettingsUpdateRequest(BaseModel):
    llm_provider: Literal[
        "gemini", "openai", "anthropic", "openai_compatible", "ollama", "fake_scripted"
    ]
    llm_model: str = Field(min_length=1, max_length=160)
    llm_api_key: str | None = Field(default=None, max_length=512)
    llm_base_url: str | None = Field(default=None, max_length=512)


class LLMSettingsResponse(BaseModel):
    llm_provider: str
    llm_model: str
    llm_base_url: str | None = None
    has_api_key: bool


class RunChatMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    mode: Literal["auto", "consult", "modify"] = "auto"


class ChatMessageItem(BaseModel):
    id: str
    sequence_id: int
    role: Literal["user", "assistant"]
    content: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)
    follow_up_run_id: str | None = None
    timestamp: datetime


