"""Pydantic V2 contracts for all agent structured inputs/outputs, tools, and budgets."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.domain.enums import AgentRole, ApprovalStatus, SideEffectClass, TaskStatus


class CodeCitation(BaseModel):
    """Grounded source-code evidence returned by RAG or file inspection."""

    path: str
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    revision_id: str
    symbol: str | None = None
    score: float | None = None
    rationale: str = ""

    @model_validator(mode="after")
    def _validate_range(self) -> CodeCitation:
        if self.line_end < self.line_start:
            self.line_end = self.line_start
        return self


class TaskSpec(BaseModel):
    """Atomic engineering subtask scheduled by Product Owner / Architect / Supervisor."""

    task_id: str
    title: str
    description: str = ""
    assigned_role: Literal["backend_dev", "frontend_dev", "qa_engineer"]
    depends_on: list[str] = Field(default_factory=list)
    target_paths: list[str] = Field(default_factory=list)
    acceptance_criteria_ids: list[str] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.PENDING


class RequirementsSpec(BaseModel):
    """Structured output of the Product Owner agent."""

    summary: str
    business_goal: str
    in_scope: list[str] = Field(min_length=1)
    out_of_scope: list[str] = Field(default_factory=list)
    acceptance_criteria: dict[str, str] = Field(min_length=1)
    tasks: list[TaskSpec] = Field(min_length=1)
    assumptions: list[str] = Field(default_factory=list)
    blocking_questions: list[str] = Field(default_factory=list)


class ApiEndpointContract(BaseModel):
    """API contract item inside TechnicalDesign."""

    method: str
    path: str
    request_summary: str = ""
    response_summary: str = ""
    status_codes: list[int] = Field(default_factory=lambda: [200])


class TechnicalDesign(BaseModel):
    """Structured output of the Software Architect agent."""

    architecture_summary: str
    citations: list[CodeCitation] = Field(min_length=1)
    backend_needed: bool = True
    frontend_needed: bool = False
    migrations_needed: bool = False
    affected_files: list[str] = Field(min_length=1)
    api_contracts: list[ApiEndpointContract] = Field(default_factory=list)
    data_model_changes: list[str] = Field(default_factory=list)
    implementation_steps: list[str] = Field(min_length=1)
    test_strategy: list[str] = Field(min_length=1)
    risks: list[str] = Field(default_factory=list)


class SupervisorDecision(BaseModel):
    """Structured routing output of the Supervisor / Orchestrator."""

    next_role: Literal[
        "backend_dev",
        "frontend_dev",
        "qa_engineer",
        "code_reviewer",
        "devops",
        "blocked",
    ]
    active_task_id: str | None = None
    rationale: str
    repair_instructions: list[str] = Field(default_factory=list)


class ImplementationReport(BaseModel):
    """Structured output of Backend and Frontend Developer agents."""

    role: Literal["backend_dev", "frontend_dev"]
    task_id: str | None = None
    summary: str
    modified_files: list[str] = Field(default_factory=list)
    created_files: list[str] = Field(default_factory=list)
    local_verification_notes: list[str] = Field(default_factory=list)
    unresolved_issues: list[str] = Field(default_factory=list)


class TestReport(BaseModel):
    """Structured output of the QA Engineer agent backed by real runner artifacts."""

    __test__ = False

    passed: bool
    total_tests: int = Field(ge=0)
    passed_tests: int = Field(ge=0)
    failed_tests: int = Field(ge=0)
    regression_detected: bool = False
    executed_profiles: list[str] = Field(default_factory=list)
    artifact_refs: list[str] = Field(default_factory=list)
    authored_test_files: list[str] = Field(default_factory=list)
    failure_summaries: list[str] = Field(default_factory=list)
    repair_recommendations: list[str] = Field(default_factory=list)


class ReviewFinding(BaseModel):
    """Single actionable finding emitted by the Code Reviewer agent."""

    severity: Literal["blocking", "warning", "nit"]
    category: Literal["correctness", "requirements", "architecture", "security", "tests"]
    path: str
    line: int | None = Field(default=None, ge=1)
    message: str
    suggested_fix: str


class ReviewReport(BaseModel):
    """Structured output of the Code Reviewer agent."""

    verdict: Literal["approved", "changes_requested"]
    summary: str
    requirement_coverage: dict[str, bool] = Field(default_factory=dict)
    findings: list[ReviewFinding] = Field(default_factory=list)

    @model_validator(mode="after")
    def _enforce_blocking_consistency(self) -> ReviewReport:
        has_blocking = any(f.severity == "blocking" for f in self.findings)
        if has_blocking and self.verdict == "approved":
            self.verdict = "changes_requested"
        return self


class PullRequestDraft(BaseModel):
    """Structured output of DevOps agent preparing release & approval evidence."""

    title: str
    body_markdown: str
    base_branch: str
    head_branch: str
    head_commit_sha: str
    diff_sha256: str
    changed_files: list[str] = Field(default_factory=list)
    test_evidence_summary: str
    review_verdict: str


class ImprovementProposal(BaseModel):
    """Actionable UI/UX, gameplay/product, or architectural upgrade proposed during Squad consultation."""

    proposal_id: str
    title: str
    category: Literal["ui_ux", "feature", "architecture", "performance", "quality"]
    impact: Literal["high", "medium", "low"] = "high"
    rationale: str
    affected_files: list[str] = Field(default_factory=list)
    implementation_prompt: str


class SquadConsultationReport(BaseModel):
    """Structured output when the squad reviews/brainstorms UI/UX & product improvements with the user."""

    ui_ux_critique: str
    architecture_and_code_notes: str
    overall_recommendation: str
    proposals: list[ImprovementProposal] = Field(min_length=1)


class ApprovalPayload(BaseModel):
    """Cryptographically bound human-in-the-loop approval request."""

    approval_id: str
    run_id: str
    repository: str
    base_branch: str
    head_branch: str
    head_commit_sha: str
    diff_sha256: str
    pr_title: str
    pr_body_markdown: str
    changed_files: list[str]
    status: ApprovalStatus = ApprovalStatus.PENDING
    requested_actions: list[str] = Field(
        default_factory=lambda: ["push_branch", "create_pull_request"]
    )


class BudgetConfig(BaseModel):
    """Server-side workflow budget ceilings."""

    max_agent_iterations: int = 25
    max_tool_calls: int = 80
    max_repair_attempts: int = 3
    max_run_seconds: int = 900
    max_run_tokens: int = 250_000
    max_run_cost_usd: float = 5.0


class BudgetLedger(BaseModel):
    """Live consumed workflow budget counters."""

    agent_iterations: int = 0
    tool_calls: int = 0
    repair_attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    started_at_iso: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class ToolErrorDetail(BaseModel):
    """Structured tool error metadata."""

    code: str
    message: str
    retryable: bool = False


class ToolResultEnvelope(BaseModel):
    """Uniform typed result envelope for every tool execution (Section 8)."""

    tool_call_id: str
    tool_name: str
    agent_role: AgentRole
    side_effect: SideEffectClass
    status: Literal["success", "error", "denied"]
    duration_ms: int = Field(ge=0)
    artifact_refs: list[str] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)
    error: ToolErrorDetail | None = None
