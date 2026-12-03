"""API contract, ownership isolation, async indexing, workflow lifecycle, and SSE replay tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.config import Settings
from app.domain.contracts import (
    CodeCitation,
    ImplementationReport,
    PullRequestDraft,
    RequirementsSpec,
    ReviewReport,
    TaskSpec,
    TechnicalDesign,
    TestReport,
)
from app.domain.enums import AgentRole
from app.main import create_app
from app.tools.catalog import build_tools_for_role
from app.tools.gateway import ToolGateway


def _make_api_fixture_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "greeter.py").write_text(
        "def greet(name: str) -> str:\n    return f'Hello, {name}'\n",
        encoding="utf-8",
    )
    (path / "tests").mkdir()
    (path / "tests" / "test_greeter.py").write_text(
        "from greeter import greet\n\ndef test_greet():\n    assert greet('Ada') == 'Hello, Ada'\n",
        encoding="utf-8",
    )


@pytest.mark.asyncio
async def test_fastapi_endpoints_auth_indexing_sse_replay_diff_artifacts_and_approval(
    tmp_path: Path,
) -> None:
    repo_dir = tmp_path / "allowed" / "greeter_app"
    _make_api_fixture_repo(repo_dir)

    settings = Settings(
        llm_provider="fake_scripted",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'api.db'}",
        checkpoint_database_url=f"sqlite:///{tmp_path / 'ckpt.sqlite'}",
        qdrant_url=":memory:",
        embedding_provider="deterministic_hash",
        workspace_root=tmp_path / "ws",
        artifact_root=tmp_path / "art",
        allowed_local_roots=str(tmp_path / "allowed"),
        sandbox_mode="local_restricted",
        use_in_memory_queue=True,
        require_auth=True,
    )

    async def scripted_handler(
        role: AgentRole, state: dict[str, Any], gateway: ToolGateway
    ) -> BaseModel:
        tools = {t.name: t for t in build_tools_for_role(gateway, role)}
        if role == AgentRole.PRODUCT_OWNER:
            return RequirementsSpec(
                summary="Add shout flag to greet()",
                business_goal="Support uppercase greeting",
                in_scope=["Add shout: bool = False to greet"],
                acceptance_criteria={"AC1": "greet('Ada', shout=True) == 'HELLO, ADA!'"},
                tasks=[
                    TaskSpec(task_id="t1", title="Update greet", assigned_role="backend_dev"),
                    TaskSpec(task_id="t2", title="Test shout", assigned_role="qa_engineer", depends_on=["t1"]),
                ],
            )
        if role == AgentRole.ARCHITECT:
            await tools["search_code"].ainvoke({"query": "greet"})
            return TechnicalDesign(
                architecture_summary="Add shout parameter to greeter.py",
                citations=[
                    CodeCitation(
                        path="greeter.py",
                        line_start=1,
                        line_end=2,
                        revision_id=gateway.ctx.base_commit_sha,
                        symbol="greet",
                    )
                ],
                backend_needed=True,
                frontend_needed=False,
                affected_files=["greeter.py", "tests/test_greeter.py"],
                implementation_steps=["Update greet signature"],
                test_strategy=["Add test_greet_shout"],
            )
        if role == AgentRole.BACKEND_DEV:
            await tools["read_file"].ainvoke({"path": "greeter.py"})
            await tools["write_file"].ainvoke(
                {
                    "path": "greeter.py",
                    "content": (
                        "def greet(name: str, shout: bool = False) -> str:\n"
                        "    msg = f'Hello, {name}'\n"
                        "    return f'{msg.upper()}!' if shout else msg\n"
                    ),
                }
            )
            return ImplementationReport(
                role="backend_dev", task_id="t1", summary="Added shout option", modified_files=["greeter.py"]
            )
        if role == AgentRole.QA_ENGINEER:
            await tools["read_file"].ainvoke({"path": "tests/test_greeter.py"})
            await tools["write_file"].ainvoke(
                {
                    "path": "tests/test_greeter.py",
                    "content": (
                        "from greeter import greet\n\n"
                        "def test_greet():\n    assert greet('Ada') == 'Hello, Ada'\n\n"
                        "def test_greet_shout():\n    assert greet('Ada', shout=True) == 'HELLO, ADA!'\n"
                    ),
                }
            )
            await tools["run_tests"].ainvoke({"profile_name": "python_pytest", "extra_args": []})
            return TestReport(passed=True, total_tests=2, passed_tests=2, failed_tests=0)
        if role == AgentRole.CODE_REVIEWER:
            return ReviewReport(verdict="approved", summary="Clean and tested.")
        if role == AgentRole.DEVOPS:
            return PullRequestDraft(
                title="feat: add shout flag to greet",
                body_markdown="Verified by pytest.",
                base_branch="main",
                head_branch="devsquad/shout",
                head_commit_sha="",
                diff_sha256="",
                test_evidence_summary="2 passed",
                review_verdict="approved",
            )
        raise AssertionError(role)

    fastapi_app = create_app(settings, scripted_handler=scripted_handler)
    auth_headers = {
        "X-API-Key": settings.devsquad_api_key.get_secret_value(),
        "X-Operator-Id": "alice",
    }

    async with fastapi_app.router.lifespan_context(fastapi_app):
        transport = ASGITransport(app=fastapi_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Unauthenticated call rejected with 401
            unauth = await client.get("/api/projects")
            assert unauth.status_code == 401

            # 2. Outside-allowed-roots path rejected with 403
            forbidden_proj = await client.post(
                "/api/projects",
                headers=auth_headers,
                json={"name": "bad", "repo_url_or_path": "/etc"},
            )
            assert forbidden_proj.status_code == 403

            # 3. Create valid project + trigger async index
            proj_resp = await client.post(
                "/api/projects",
                headers=auth_headers,
                json={"name": "greeter", "repo_url_or_path": str(repo_dir)},
            )
            assert proj_resp.status_code == 201
            proj_id = proj_resp.json()["id"]

            idx_resp = await client.post(f"/api/projects/{proj_id}/index", headers=auth_headers)
            assert idx_resp.status_code == 202
            await fastapi_app.state.container.dispatcher.wait_for_idle()

            idx_status = await client.get(f"/api/projects/{proj_id}/index", headers=auth_headers)
            assert idx_status.json()["status"] == "ready"
            assert idx_status.json()["chunk_count"] >= 2

            # 4. Cross-operator ownership check -> bob cannot view alice's project
            bob_headers = {
                "X-API-Key": settings.devsquad_api_key.get_secret_value(),
                "X-Operator-Id": "bob",
            }
            assert (await client.get(f"/api/projects/{proj_id}", headers=bob_headers)).status_code == 404

            # 5. Start workflow run -> executes to awaiting_approval
            run_resp = await client.post(
                f"/api/projects/{proj_id}/runs",
                headers=auth_headers,
                json={"feature_request": "Add shout=True uppercase mode to greet()"},
            )
            assert run_resp.status_code == 202
            run_id = run_resp.json()["id"]
            await fastapi_app.state.container.dispatcher.wait_for_idle()

            detail = (await client.get(f"/api/runs/{run_id}", headers=auth_headers)).json()
            assert detail["status"] == "awaiting_approval"
            approval_id = detail["approvals"][0]["id"]

            # 6. Inspect diff & artifacts endpoints
            diff_data = (await client.get(f"/api/runs/{run_id}/diff", headers=auth_headers)).json()
            assert "shout: bool = False" in diff_data["diff"]
            assert diff_data["diff_sha256"] == detail["approvals"][0]["diff_sha256"]

            arts = (await client.get(f"/api/runs/{run_id}/artifacts", headers=auth_headers)).json()
            assert len(arts) >= 2
            art_body = (
                await client.get(
                    f"/api/runs/{run_id}/artifacts/{arts[0]['id']}", headers=auth_headers
                )
            ).json()
            assert "content" in art_body

            # 7. Approve exact diff -> completes run!
            approve_resp = await client.post(
                f"/api/runs/{run_id}/approvals/{approval_id}",
                headers=auth_headers,
                json={"decision": "approve", "skip_remote_push": True},
            )
            assert approve_resp.status_code == 200
            await fastapi_app.state.container.dispatcher.wait_for_idle()

            final_detail = (await client.get(f"/api/runs/{run_id}", headers=auth_headers)).json()
            assert final_detail["status"] == "completed"

            # 8. Replayable SSE stream with Last-Event-ID!
            sse_all = await client.get(
                f"/api/runs/{run_id}/events?follow=false", headers=auth_headers
            )
            assert sse_all.status_code == 200
            assert "event: run.completed" in sse_all.text

            sse_replayed = await client.get(
                f"/api/runs/{run_id}/events?follow=false",
                headers={**auth_headers, "Last-Event-ID": "5"},
            )
            assert "id: 1\r\n" not in sse_replayed.text
            assert "event: run.completed" in sse_replayed.text
