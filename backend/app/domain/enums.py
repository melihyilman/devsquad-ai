"""Canonical domain enumerations for workflow states, agent roles, and tool permissions."""

from __future__ import annotations

from enum import StrEnum


class RunStatus(StrEnum):
    """Lifecycle states of a DevSquad workflow run."""

    QUEUED = "queued"
    PREPARING = "preparing"
    INDEXING = "indexing"
    RUNNING = "running"
    AWAITING_INPUT = "awaiting_input"
    AWAITING_APPROVAL = "awaiting_approval"
    PUBLISHING = "publishing"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in {
            RunStatus.COMPLETED,
            RunStatus.FAILED,
            RunStatus.BLOCKED,
            RunStatus.CANCELLED,
        }


class IndexStatus(StrEnum):
    """Lifecycle states of a Code RAG repository index."""

    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class AgentRole(StrEnum):
    """Specialized engineering roles inside DevSquad AI."""

    SUPERVISOR = "supervisor"
    PRODUCT_OWNER = "product_owner"
    ARCHITECT = "architect"
    UI_UX_REVIEWER = "ui_ux_reviewer"
    BACKEND_DEV = "backend_dev"
    FRONTEND_DEV = "frontend_dev"
    QA_ENGINEER = "qa_engineer"
    CODE_REVIEWER = "code_reviewer"
    DEVOPS = "devops"


class TaskStatus(StrEnum):
    """Execution states of decomposed engineering tasks."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"


class ApprovalStatus(StrEnum):
    """Human-in-the-loop approval decision states."""

    PENDING = "pending"
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"
    REJECTED = "rejected"
    INVALIDATED = "invalidated"


class SideEffectClass(StrEnum):
    """Security classification of tool operations."""

    READ_ONLY = "read_only"
    EXTERNAL_READ = "external_read"
    WORKSPACE_WRITE = "workspace_write"
    SANDBOX_EXEC = "sandbox_exec"
    LOCAL_GIT_WRITE = "local_git_write"
    APPROVAL_GATE = "approval_gate"
    EXTERNAL_WRITE = "external_write"
