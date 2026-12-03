"""Externalized RBAC permission matrix, Read-Before-Write tracking, QA Integrity, and Approval Gate."""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.domain.enums import AgentRole, ApprovalStatus
from app.domain.errors import (
    ApprovalRequiredError,
    PolicyViolationError,
    ReadBeforeWriteError,
)
from app.persistence.models import ApprovalRequestModel

# Declarative role-based tool access matrix (Section 4 & Section 8)
ROLE_ALLOWED_TOOLS: dict[AgentRole, frozenset[str]] = {
    AgentRole.SUPERVISOR: frozenset(
        {
            "get_repository_info",
            "list_files",
            "get_git_diff",
            "read_artifact",
        }
    ),
    AgentRole.PRODUCT_OWNER: frozenset(
        {
            "get_repository_info",
            "list_files",
            "read_file",
            "search_code",
            "search_text",
            "read_issue",
        }
    ),
    AgentRole.ARCHITECT: frozenset(
        {
            "get_repository_info",
            "list_files",
            "read_file",
            "search_code",
            "search_text",
            "find_symbol",
            "inspect_dependencies",
            "read_issue",
        }
    ),
    AgentRole.UI_UX_REVIEWER: frozenset(
        {
            "get_repository_info",
            "list_files",
            "read_file",
            "search_code",
            "search_text",
            "find_symbol",
            "get_git_diff",
        }
    ),
    AgentRole.BACKEND_DEV: frozenset(
        {
            "get_repository_info",
            "list_files",
            "read_file",
            "search_code",
            "search_text",
            "find_symbol",
            "inspect_dependencies",
            "get_git_diff",
            "apply_patch",
            "write_file",
            "delete_file",
            "run_build",
            "run_tests",
            "run_lint",
            "read_artifact",
        }
    ),
    AgentRole.FRONTEND_DEV: frozenset(
        {
            "get_repository_info",
            "list_files",
            "read_file",
            "search_code",
            "search_text",
            "find_symbol",
            "inspect_dependencies",
            "get_git_diff",
            "apply_patch",
            "write_file",
            "delete_file",
            "run_build",
            "run_tests",
            "run_lint",
            "read_artifact",
        }
    ),
    AgentRole.QA_ENGINEER: frozenset(
        {
            "get_repository_info",
            "list_files",
            "read_file",
            "search_code",
            "search_text",
            "find_symbol",
            "get_git_diff",
            "apply_patch",
            "write_file",
            "run_build",
            "run_tests",
            "run_lint",
            "read_artifact",
        }
    ),
    # Code Reviewer NEVER modifies source code directly (Section 4)
    AgentRole.CODE_REVIEWER: frozenset(
        {
            "get_repository_info",
            "list_files",
            "read_file",
            "search_code",
            "search_text",
            "find_symbol",
            "inspect_dependencies",
            "get_git_diff",
            "read_artifact",
        }
    ),
    AgentRole.DEVOPS: frozenset(
        {
            "get_repository_info",
            "get_git_diff",
            "read_artifact",
            "run_build",
            "run_tests",
            "create_branch",
            "git_commit",
            "prepare_pull_request",
            "request_human_approval",
            "push_branch",
            "create_pull_request",
        }
    ),
}


def is_test_file_path(rel_path: str) -> bool:
    lower = rel_path.lower()
    parts = Path(lower).parts
    name = Path(lower).name
    return (
        "tests" in parts
        or "__tests__" in parts
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name.endswith(".test.ts")
        or name.endswith(".test.tsx")
        or name.endswith(".spec.ts")
        or name.endswith(".spec.tsx")
    )


class ExecutionPolicyEngine:
    """Server-side policy enforcement independent of LLM prompts."""

    def __init__(self) -> None:
        # Maps (role, normalized_rel_path) -> sha256 of full file at last read_file call
        self._read_ledger: dict[tuple[AgentRole, str], str] = {}

    def assert_tool_allowed(self, role: AgentRole, tool_name: str) -> None:
        allowed = ROLE_ALLOWED_TOOLS.get(role, frozenset())
        if tool_name not in allowed:
            raise PolicyViolationError(
                f"Agent role {role.value!r} is not authorized to invoke tool {tool_name!r}.",
                code="unauthorized_tool_for_role",
            )

    def record_file_read(self, role: AgentRole, rel_path: str, full_file_content: str) -> None:
        digest = hashlib.sha256(full_file_content.encode("utf-8", errors="ignore")).hexdigest()
        self._read_ledger[(role, rel_path)] = digest

    def assert_write_allowed(
        self,
        *,
        role: AgentRole,
        rel_path: str,
        existing_file_content: str | None,
        new_file_content: str | None,
        require_prior_read: bool = True,
    ) -> None:
        # 1. QA Engineer can ONLY create/edit test files and cannot strip existing assertions
        if role == AgentRole.QA_ENGINEER:
            if not is_test_file_path(rel_path):
                raise PolicyViolationError(
                    f"QA Engineer may only modify test files; attempted write to {rel_path!r}.",
                    code="qa_non_test_write_forbidden",
                )
            if new_file_content is None:
                raise PolicyViolationError(
                    f"QA Engineer is forbidden from deleting test file {rel_path!r}.",
                    code="qa_test_deletion_forbidden",
                )
            if existing_file_content is not None:
                lowered_new = new_file_content.lower()
                if "pytest.mark.skip" in lowered_new and "pytest.mark.skip" not in existing_file_content.lower():
                    raise PolicyViolationError(
                        "QA Engineer is forbidden from introducing test skips to mask failures.",
                        code="qa_test_skip_forbidden",
                    )
                old_asserts = existing_file_content.count("assert ")
                new_asserts = new_file_content.count("assert ")
                if old_asserts > 0 and new_asserts < old_asserts:
                    raise PolicyViolationError(
                        f"QA Engineer reduced assertion count in {rel_path!r} ({old_asserts} -> {new_asserts}).",
                        code="qa_assertion_removal_forbidden",
                    )

        # 2. Read-before-write freshness check on existing files (Section 7.2)
        if existing_file_content is not None and require_prior_read:
            current_hash = hashlib.sha256(
                existing_file_content.encode("utf-8", errors="ignore")
            ).hexdigest()
            recorded_hash = self._read_ledger.get((role, rel_path))
            if recorded_hash is None:
                raise ReadBeforeWriteError(
                    f"Agent {role.value!r} must call read_file({rel_path!r}) before patching an existing file."
                )
            if recorded_hash != current_hash:
                raise ReadBeforeWriteError(
                    f"File {rel_path!r} changed since {role.value!r} last read it; re-read before patching."
                )

    @staticmethod
    def assert_valid_human_approval(
        *,
        approval: ApprovalRequestModel | None,
        expected_action: str,
        current_head_sha: str,
        current_diff_sha256: str,
        target_branch: str,
    ) -> None:
        if approval is None:
            raise ApprovalRequiredError(
                f"External action {expected_action!r} blocked: no approval record exists."
            )
        if approval.status != ApprovalStatus.APPROVED.value:
            raise ApprovalRequiredError(
                f"External action {expected_action!r} blocked: approval status is {approval.status!r}."
            )
        if expected_action not in (approval.requested_actions or []):
            raise ApprovalRequiredError(
                f"Approval {approval.id} does not authorize action {expected_action!r}."
            )
        if approval.diff_sha256 != current_diff_sha256:
            raise ApprovalRequiredError(
                "Workspace diff changed after human approval; approval is invalidated."
            )
        if approval.head_commit_sha != current_head_sha:
            raise ApprovalRequiredError(
                "HEAD commit SHA does not match approved commit SHA."
            )
        if approval.head_branch != target_branch:
            raise ApprovalRequiredError(
                f"Branch {target_branch!r} does not match approved branch {approval.head_branch!r}."
            )
        if target_branch in {"main", "master", "production"}:
            raise PolicyViolationError(
                f"Direct push to protected branch {target_branch!r} is strictly forbidden."
            )
