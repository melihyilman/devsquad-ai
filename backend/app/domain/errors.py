"""Domain-specific exceptions with machine-readable error codes."""

from __future__ import annotations


class DevSquadError(Exception):
    """Base error for DevSquad AI."""

    code: str = "devsquad_error"

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code
        self.details = details or {}


class PolicyViolationError(DevSquadError):
    """Raised when an agent or tool attempts an unauthorized or unsafe action."""

    code = "policy_violation"


class PathConfinementError(PolicyViolationError):
    """Raised when a path escapes the isolated workspace or touches forbidden paths."""

    code = "path_confinement_violation"


class ReadBeforeWriteError(PolicyViolationError):
    """Raised when apply_patch targets a file not read at its current hash."""

    code = "stale_or_unread_file_patch"


class ApprovalRequiredError(PolicyViolationError):
    """Raised when an external write lacks a valid, diff-hash-matched human approval."""

    code = "human_approval_required"


class BudgetExhaustedError(DevSquadError):
    """Raised when a workflow exceeds server-side iteration, tool, time, token, or cost caps."""

    code = "budget_exhausted"


class RunCancelledError(DevSquadError):
    """Raised when a user cooperatively cancels an active workflow run."""

    code = "run_cancelled"


class SandboxExecutionError(DevSquadError):
    """Raised when isolated container/subprocess execution fails infrastructure checks."""

    code = "sandbox_execution_error"


class StructuredOutputValidationError(DevSquadError):
    """Raised when an agent fails to produce a schema-valid structured output within retries."""

    code = "structured_output_invalid"
