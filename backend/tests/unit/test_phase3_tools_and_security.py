"""Security, RBAC, path confinement, read-before-write, QA integrity, approval gate, and sandbox tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from app.config import Settings
from app.domain.contracts import BudgetConfig, BudgetLedger
from app.domain.enums import AgentRole, ApprovalStatus
from app.domain.errors import PathConfinementError
from app.execution.artifacts import ArtifactStore
from app.execution.policy import ExecutionPolicyEngine
from app.execution.sandbox import SandboxRunner
from app.execution.workspace import WorkspaceManager, resolve_safe_workspace_path
from app.integrations.github_client import GitHubAdapter
from app.observability.redaction import SecretRedactor
from app.persistence.db import DatabaseManager
from app.persistence.repositories import DevSquadRepository
from app.retrieval.service import CodeRetrievalService
from app.tools.catalog import _define_all_tool_specs
from app.tools.gateway import ToolGateway, ToolRuntimeContext


def _unwrap_envelope(raw: str) -> dict:
    assert raw.startswith("<untrusted_tool_output")
    body = raw.split("\n", 1)[1].rsplit("\n</untrusted_tool_output>", 1)[0]
    return json.loads(body)


def _create_mini_python_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (repo_dir / "tests").mkdir()
    (repo_dir / "tests" / "test_calc.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )


@pytest.mark.asyncio
async def test_workspace_confinement_rbac_read_before_write_qa_and_approval_gates(
    tmp_path: Path,
) -> None:
    src_repo = tmp_path / "allowed" / "mini_repo"
    _create_mini_python_repo(src_repo)
    bare_remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare_remote)], check=True)

    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        qdrant_url=":memory:",
        embedding_provider="deterministic_hash",
        workspace_root=tmp_path / "ws",
        artifact_root=tmp_path / "art",
        allowed_local_roots=str(tmp_path / "allowed"),
        sandbox_mode="local_restricted",
    )
    redactor = SecretRedactor()
    db = DatabaseManager(settings.database_url)
    await db.create_all()

    ws_mgr = WorkspaceManager(settings)
    prepared = await ws_mgr.create_isolated_worktree(
        run_id="run-sec-1",
        project_id="proj-1",
        repo_url_or_path=str(src_repo),
        base_branch="main",
    )

    # 1. Path traversal, .git access, and symlink escape must be blocked
    with pytest.raises(PathConfinementError):
        resolve_safe_workspace_path(prepared.worktree_path, "../outside.txt", allow_missing_leaf=True)
    with pytest.raises(PathConfinementError):
        resolve_safe_workspace_path(prepared.worktree_path, ".git/config", allow_missing_leaf=True)

    escape_link = prepared.worktree_path / "evil_link.py"
    outside_secret = tmp_path / "host_secret.txt"
    outside_secret.write_text("TOP_SECRET", encoding="utf-8")
    escape_link.symlink_to(outside_secret)
    with pytest.raises(PathConfinementError):
        resolve_safe_workspace_path(prepared.worktree_path, "evil_link.py")
    escape_link.unlink()

    rag = CodeRetrievalService(settings)
    idx_summary = await rag.index_repository(
        repo_root=prepared.worktree_path,
        project_id="proj-1",
        repository_id="proj-1",
        revision_id=prepared.base_commit_sha,
    )

    async with db.session() as session:
        repo = DevSquadRepository(session, redactor)
        await repo.create_project(name="mini", repo_url_or_path=str(src_repo))

    ctx = ToolRuntimeContext(
        run_id="run-sec-1",
        project_id="proj-1",
        repository_id="proj-1",
        revision_id=prepared.base_commit_sha,
        base_commit_sha=prepared.base_commit_sha,
        base_branch="main",
        worktree_path=prepared.worktree_path,
        repo_url_or_path=str(src_repo),
        is_remote_github=False,
        github_repo_full_name="owner/mini",
        project_profiles={},
        base_file_hashes=idx_summary.file_hashes,
        settings=settings,
        db=db,
        workspace_manager=ws_mgr,
        sandbox_runner=SandboxRunner(settings, redactor),
        artifact_store=ArtifactStore(settings, redactor),
        retrieval_service=rag,
        github_adapter=GitHubAdapter(settings, redactor),
        policy=ExecutionPolicyEngine(),
        redactor=redactor,
        budget_config=BudgetConfig(),
        budget_ledger=BudgetLedger(),
    )
    gateway = ToolGateway(ctx)

    # 2. Reviewer attempting write_file must be DENIED by RBAC
    reviewer_tools = _define_all_tool_specs(gateway, AgentRole.CODE_REVIEWER)
    denied_raw = await reviewer_tools["write_file"].ainvoke(
        {"path": "hacked.py", "content": "x = 1\n"}
    )
    denied_env = _unwrap_envelope(denied_raw)
    assert denied_env["status"] == "denied"
    assert not (prepared.worktree_path / "hacked.py").exists()

    # 3. Backend Developer patching without read_file first must fail with stale_or_unread_file_patch
    dev_tools = _define_all_tool_specs(gateway, AgentRole.BACKEND_DEV)
    patch_text = (
        "--- a/calc.py\n"
        "+++ b/calc.py\n"
        "@@ -1,2 +1,5 @@\n"
        " def add(a: int, b: int) -> int:\n"
        "     return a + b\n"
        "+\n"
        "+def multiply(a: int, b: int) -> int:\n"
        "+    return a * b\n"
    )
    unread_res = _unwrap_envelope(await dev_tools["apply_patch"].ainvoke({"patch": patch_text}))
    assert unread_res["status"] == "error"
    assert unread_res["error"]["code"] == "stale_or_unread_file_patch"

    # Now read_file first -> apply_patch succeeds!
    read_res = _unwrap_envelope(await dev_tools["read_file"].ainvoke({"path": "calc.py"}))
    assert read_res["status"] == "success"
    patched_res = _unwrap_envelope(await dev_tools["apply_patch"].ainvoke({"patch": patch_text}))
    assert patched_res["status"] == "success"
    assert "calc.py" in patched_res["data"]["patched_files"]

    # 4. QA Engineer cannot edit non-test files OR delete assertions from existing tests!
    qa_tools = _define_all_tool_specs(gateway, AgentRole.QA_ENGINEER)
    await qa_tools["read_file"].ainvoke({"path": "calc.py"})
    qa_prod_edit = _unwrap_envelope(
        await qa_tools["write_file"].ainvoke({"path": "calc.py", "content": "def add(a, b): return 5\n"})
    )
    assert qa_prod_edit["status"] == "error"
    assert qa_prod_edit["error"]["code"] == "qa_non_test_write_forbidden"

    await qa_tools["read_file"].ainvoke({"path": "tests/test_calc.py"})
    qa_strip_assert = _unwrap_envelope(
        await qa_tools["write_file"].ainvoke(
            {"path": "tests/test_calc.py", "content": "def test_add():\n    pass\n"}
        )
    )
    assert qa_strip_assert["status"] == "error"
    assert qa_strip_assert["error"]["code"] == "qa_assertion_removal_forbidden"

    # QA adding assertions & running real sandbox pytest succeeds!
    qa_valid_test = _unwrap_envelope(
        await qa_tools["write_file"].ainvoke(
            {
                "path": "tests/test_calc.py",
                "content": (
                    "from calc import add, multiply\n\n"
                    "def test_add():\n    assert add(2, 3) == 5\n\n"
                    "def test_multiply():\n    assert multiply(3, 4) == 12\n"
                ),
            }
        )
    )
    assert qa_valid_test["status"] == "success"

    test_exec = _unwrap_envelope(
        await qa_tools["run_tests"].ainvoke({"profile_name": "python_pytest", "extra_args": []})
    )
    assert test_exec["status"] == "success"
    assert test_exec["data"]["passed"] is True
    assert len(test_exec["artifact_refs"]) == 1

    # 5. DevOps branch + commit + unapproved push BLOCKED -> approve -> push SUCCEEDS (and idempotent!)
    devops_tools = _define_all_tool_specs(gateway, AgentRole.DEVOPS)
    await devops_tools["create_branch"].ainvoke({"branch_name": "devsquad/add-multiply"})
    await devops_tools["git_commit"].ainvoke({"message": "feat: add multiply helper"})
    await devops_tools["request_human_approval"].ainvoke(
        {
            "pr_title": "feat: add multiply",
            "pr_body_markdown": "Adds multiply and unit test",
            "head_branch": "devsquad/add-multiply",
        }
    )

    # Attempt push BEFORE human approves -> MUST BE BLOCKED!
    blocked_push = _unwrap_envelope(
        await devops_tools["push_branch"].ainvoke(
            {"head_branch": "devsquad/add-multiply", "remote": str(bare_remote)}
        )
    )
    assert blocked_push["status"] == "error"
    assert blocked_push["error"]["code"] == "human_approval_required"

    # Human approves in DB
    assert ctx.active_approval_id is not None
    async with db.session() as session:
        repo = DevSquadRepository(session, redactor)
        await repo.decide_approval(
            ctx.active_approval_id, status=ApprovalStatus.APPROVED, decided_by="melih"
        )

    ok_push = _unwrap_envelope(
        await devops_tools["push_branch"].ainvoke(
            {"head_branch": "devsquad/add-multiply", "remote": str(bare_remote)}
        )
    )
    assert ok_push["status"] == "success"
    assert ok_push["data"]["pushed_branch"] == "devsquad/add-multiply"

    # Replay push -> idempotency ledger returns cached result without duplicate side effects
    replay_push = _unwrap_envelope(
        await devops_tools["push_branch"].ainvoke(
            {"head_branch": "devsquad/add-multiply", "remote": str(bare_remote)}
        )
    )
    assert replay_push["status"] == "success"
    assert replay_push["data"]["idempotent_replay"] is True

    await rag.close()
    await db.dispose()
