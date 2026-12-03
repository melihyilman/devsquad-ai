"""Complete catalog of all 21 typed DevSquad AI tools (Section 8) bound via LangChain StructuredTool."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.domain.enums import AgentRole, SideEffectClass
from app.execution.policy import ROLE_ALLOWED_TOOLS
from app.execution.workspace import resolve_safe_workspace_path
from app.persistence.repositories import DevSquadRepository
from app.retrieval.exclusion import IngestionExclusionPolicy
from app.tools.gateway import ToolGateway


# --- Typed Input Schemas ---
class EmptyArgs(BaseModel):
    pass


class ListFilesArgs(BaseModel):
    directory: str = Field(default=".", description="Relative directory inside workspace.")
    max_entries: int = Field(default=200, ge=1, le=1000)


class ReadFileArgs(BaseModel):
    path: str = Field(description="Relative file path inside workspace.")
    start_line: int = Field(default=1, ge=1)
    end_line: int = Field(default=300, ge=1)


class SearchCodeArgs(BaseModel):
    query: str = Field(min_length=2, description="Semantic or symbol search query.")
    top_k: int = Field(default=6, ge=1, le=20)
    language: str | None = Field(default=None, description="Optional language filter (python, tsx, typescript).")
    path_prefix: str | None = Field(default=None, description="Optional path prefix filter.")


class SearchTextArgs(BaseModel):
    pattern: str = Field(min_length=1, description="Exact substring or identifier to search.")
    path_prefix: str | None = Field(default=None)
    max_matches: int = Field(default=40, ge=1, le=150)


class FindSymbolArgs(BaseModel):
    symbol: str = Field(min_length=1, description="Function, class, method, or component identifier.")
    exact: bool = Field(default=False)


class ReadIssueArgs(BaseModel):
    issue_number: int = Field(ge=1)


class ApplyPatchArgs(BaseModel):
    patch: str = Field(min_length=10, description="Standard unified diff (--- a/path, +++ b/path, @@ hunks).")


class WriteFileArgs(BaseModel):
    path: str = Field(description="Relative path of file to create or overwrite.")
    content: str = Field(description="Complete UTF-8 file content.")


class DeleteFileArgs(BaseModel):
    path: str = Field(description="Relative path of obsolete workspace file to remove.")


class RunProfileArgs(BaseModel):
    profile_name: str = Field(description="Allowlisted execution profile name (e.g. python_pytest, node_test).")
    extra_args: list[str] = Field(default_factory=list, description="Optional safe relative test file paths.")


class ReadArtifactArgs(BaseModel):
    artifact_id: str = Field(description="Artifact UUID returned by build/test/lint tools.")
    max_chars: int = Field(default=8000, ge=200, le=20000)


class CreateBranchArgs(BaseModel):
    branch_name: str = Field(min_length=3, max_length=140, description="Feature branch name (e.g. devsquad/add-coupons).")


class GitCommitArgs(BaseModel):
    message: str = Field(min_length=5, max_length=300, description="Conventional commit message.")


class PreparePullRequestArgs(BaseModel):
    title: str = Field(min_length=5, max_length=240)
    body_markdown: str = Field(min_length=10)
    head_branch: str = Field(min_length=3, max_length=140)


class RequestHumanApprovalArgs(BaseModel):
    pr_title: str = Field(min_length=5, max_length=240)
    pr_body_markdown: str = Field(min_length=10)
    head_branch: str = Field(min_length=3, max_length=140)


class PushBranchArgs(BaseModel):
    head_branch: str = Field(min_length=3, max_length=140)
    remote: str = Field(default="origin")


class CreatePullRequestArgs(BaseModel):
    title: str = Field(min_length=5, max_length=240)
    body_markdown: str = Field(min_length=10)
    head_branch: str = Field(min_length=3, max_length=140)


def build_tools_for_role(gateway: ToolGateway, role: AgentRole, *, include_unauthorized: bool = False) -> list[StructuredTool]:
    """Build LangChain StructuredTools mediated by ToolGateway for a given AgentRole."""
    all_specs = _define_all_tool_specs(gateway, role)
    allowed_names = ROLE_ALLOWED_TOOLS.get(role, frozenset())
    if include_unauthorized:
        return list(all_specs.values())
    return [tool for name, tool in all_specs.items() if name in allowed_names]


def _define_all_tool_specs(gateway: ToolGateway, role: AgentRole) -> dict[str, StructuredTool]:
    ctx = gateway.ctx

    async def _get_repository_info() -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            manifests = [
                p
                for p in (
                    "pyproject.toml",
                    "requirements.txt",
                    "backend/pyproject.toml",
                    "backend/requirements.txt",
                    "package.json",
                    "frontend/package.json",
                )
                if (ctx.worktree_path / p).is_file()
            ]
            head_sha = await ctx.workspace_manager.get_head_sha(ctx.worktree_path)
            return (
                {
                    "project_id": ctx.project_id,
                    "repository": ctx.github_repo_full_name or str(ctx.repo_url_or_path),
                    "base_branch": ctx.base_branch,
                    "base_commit_sha": ctx.base_commit_sha,
                    "current_head_sha": head_sha,
                    "manifests": manifests,
                    "project_profiles": list(ctx.project_profiles.keys()),
                },
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="get_repository_info",
            side_effect=SideEffectClass.READ_ONLY,
            args={},
            handler=_impl,
        )

    async def _list_files(directory: str = ".", max_entries: int = 200) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            policy = IngestionExclusionPolicy(ctx.worktree_path)
            prefix = "" if directory in {".", "", "/"} else directory.strip("/") + "/"
            files = [
                rel
                for rel, _ in policy.iter_eligible_files()
                if not prefix or rel.startswith(prefix)
            ]
            return (
                {
                    "directory": directory,
                    "total_matching": len(files),
                    "files": files[:max_entries],
                },
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="list_files",
            side_effect=SideEffectClass.READ_ONLY,
            args={"directory": directory, "max_entries": max_entries},
            handler=_impl,
        )

    async def _read_file(path: str, start_line: int = 1, end_line: int = 300) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            resolved = resolve_safe_workspace_path(ctx.worktree_path, path)
            rel_norm = resolved.relative_to(ctx.worktree_path.resolve()).as_posix()
            full_text = resolved.read_text(encoding="utf-8", errors="replace")
            ctx.policy.record_file_read(role, rel_norm, full_text)
            lines = full_text.splitlines()
            s_idx = max(1, start_line)
            e_idx = min(len(lines), max(s_idx, end_line))
            numbered = "\n".join(
                f"{line_no}: {lines[line_no - 1]}" for line_no in range(s_idx, e_idx + 1)
            )
            return (
                {
                    "path": rel_norm,
                    "start_line": s_idx,
                    "end_line": e_idx,
                    "total_lines": len(lines),
                    "content": numbered,
                },
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="read_file",
            side_effect=SideEffectClass.READ_ONLY,
            args={"path": path, "start_line": start_line, "end_line": end_line},
            handler=_impl,
        )

    async def _search_code(
        query: str,
        top_k: int = 6,
        language: str | None = None,
        path_prefix: str | None = None,
    ) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            hits = await ctx.retrieval_service.search_code(
                project_id=ctx.project_id,
                repository_id=ctx.repository_id,
                revision_id=ctx.revision_id,
                query=query,
                top_k=top_k,
                language_filter=language,
                path_prefix=path_prefix,
                worktree_root=ctx.worktree_path,
                base_file_hashes=ctx.base_file_hashes,
            )
            evidence = [h.to_evidence_dict() for h in hits]
            ctx.collected_citations.extend(
                {
                    "path": h.path,
                    "line_start": h.line_start,
                    "line_end": h.line_end,
                    "revision_id": h.revision_id,
                    "symbol": h.symbol,
                    "score": round(h.rerank_score, 4),
                }
                for h in hits
            )
            return ({"query": query, "results": evidence}, [])

        return await gateway.execute(
            role=role,
            tool_name="search_code",
            side_effect=SideEffectClass.READ_ONLY,
            args={"query": query, "top_k": top_k, "language": language, "path_prefix": path_prefix},
            handler=_impl,
        )

    async def _search_text(
        pattern: str, path_prefix: str | None = None, max_matches: int = 40
    ) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            policy = IngestionExclusionPolicy(ctx.worktree_path)
            matches: list[dict[str, Any]] = []
            needle = pattern.lower()
            for rel, abs_path in policy.iter_eligible_files():
                if path_prefix and not rel.startswith(path_prefix):
                    continue
                lines = abs_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                for idx, line in enumerate(lines, start=1):
                    if needle in line.lower():
                        matches.append({"path": rel, "line": idx, "snippet": line.strip()[:220]})
                        if len(matches) >= max_matches:
                            return ({"pattern": pattern, "matches": matches, "truncated": True}, [])
            return ({"pattern": pattern, "matches": matches, "truncated": False}, [])

        return await gateway.execute(
            role=role,
            tool_name="search_text",
            side_effect=SideEffectClass.READ_ONLY,
            args={"pattern": pattern, "path_prefix": path_prefix, "max_matches": max_matches},
            handler=_impl,
        )

    async def _find_symbol(symbol: str, exact: bool = False) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            locations = ctx.retrieval_service.find_symbols_in_workspace(
                ctx.worktree_path, symbol, exact=exact
            )
            return (
                {
                    "symbol": symbol,
                    "matches": [
                        {
                            "name": loc.name,
                            "qualified_name": loc.qualified_name,
                            "kind": loc.kind,
                            "path": loc.path,
                            "line_start": loc.line_start,
                            "line_end": loc.line_end,
                            "signature": loc.signature,
                        }
                        for loc in locations[:30]
                    ],
                },
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="find_symbol",
            side_effect=SideEffectClass.READ_ONLY,
            args={"symbol": symbol, "exact": exact},
            handler=_impl,
        )

    async def _inspect_dependencies() -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            found: dict[str, Any] = {}
            for candidate in (
                "pyproject.toml",
                "requirements.txt",
                "backend/pyproject.toml",
                "backend/requirements.txt",
                "package.json",
                "frontend/package.json",
            ):
                p = ctx.worktree_path / candidate
                if p.is_file():
                    raw = p.read_text(encoding="utf-8", errors="ignore")
                    if candidate.endswith("package.json"):
                        try:
                            pkg = json.loads(raw)
                            found[candidate] = {
                                "dependencies": pkg.get("dependencies", {}),
                                "devDependencies": pkg.get("devDependencies", {}),
                                "scripts": pkg.get("scripts", {}),
                            }
                        except json.JSONDecodeError:
                            found[candidate] = raw[:2000]
                    else:
                        found[candidate] = raw[:3000]
            return ({"manifests": found}, [])

        return await gateway.execute(
            role=role,
            tool_name="inspect_dependencies",
            side_effect=SideEffectClass.READ_ONLY,
            args={},
            handler=_impl,
        )

    async def _get_git_diff() -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            diff_text, diff_sha, changed = await ctx.workspace_manager.get_diff_against_base(
                ctx.worktree_path, ctx.base_commit_sha
            )
            return (
                {
                    "base_commit_sha": ctx.base_commit_sha,
                    "diff_sha256": diff_sha,
                    "changed_files": changed,
                    "diff": diff_text[:10000],
                    "truncated": len(diff_text) > 10000,
                },
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="get_git_diff",
            side_effect=SideEffectClass.READ_ONLY,
            args={},
            handler=_impl,
        )

    async def _read_issue(issue_number: int) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            repo_name = ctx.github_repo_full_name or ""
            issue_data = await ctx.github_adapter.read_issue(repo_name, issue_number)
            return (issue_data, [])

        return await gateway.execute(
            role=role,
            tool_name="read_issue",
            side_effect=SideEffectClass.EXTERNAL_READ,
            args={"issue_number": issue_number},
            handler=_impl,
        )

    async def _apply_patch(patch: str) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            from unidiff import PatchSet

            ps = PatchSet(patch)
            pre_contents: dict[str, str | None] = {}
            for pf in ps:
                rel_p = pf.path[2:] if pf.path.startswith(("a/", "b/")) else pf.path
                target = resolve_safe_workspace_path(
                    ctx.worktree_path, rel_p, allow_missing_leaf=pf.is_added_file
                )
                rel_norm = target.relative_to(ctx.worktree_path.resolve()).as_posix()
                existing_txt = target.read_text(encoding="utf-8") if target.is_file() else None
                pre_contents[rel_norm] = existing_txt
                # Check pre-read requirement before mutating disk
                ctx.policy.assert_write_allowed(
                    role=role,
                    rel_path=rel_norm,
                    existing_file_content=existing_txt,
                    new_file_content=None if pf.is_removed_file else "pending_patch",
                    require_prior_read=not pf.is_added_file,
                )

            touched = ctx.workspace_manager.apply_unified_patch(ctx.worktree_path, patch)

            # Post-verify QA assertion integrity & refresh read ledger with updated file content
            for rel_p in touched:
                target = resolve_safe_workspace_path(ctx.worktree_path, rel_p, allow_missing_leaf=True)
                new_txt = target.read_text(encoding="utf-8") if target.is_file() else None
                try:
                    ctx.policy.assert_write_allowed(
                        role=role,
                        rel_path=rel_p,
                        existing_file_content=pre_contents.get(rel_p),
                        new_file_content=new_txt,
                        require_prior_read=False,
                    )
                except Exception:
                    # Rollback violated file immediately
                    old_val = pre_contents.get(rel_p)
                    if old_val is None and target.exists():
                        target.unlink()
                    elif old_val is not None:
                        target.write_text(old_val, encoding="utf-8")
                    raise
                if new_txt is not None:
                    ctx.policy.record_file_read(role, rel_p, new_txt)

            _, diff_sha, changed_all = await ctx.workspace_manager.get_diff_against_base(
                ctx.worktree_path, ctx.base_commit_sha
            )
            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                await repo.invalidate_approvals_if_diff_changed(ctx.run_id, diff_sha)

            return (
                {
                    "patched_files": touched,
                    "all_changed_files": changed_all,
                    "diff_sha256": diff_sha,
                },
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="apply_patch",
            side_effect=SideEffectClass.WORKSPACE_WRITE,
            args={"patch": patch},
            handler=_impl,
        )

    async def _write_file(path: str, content: str) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            target = resolve_safe_workspace_path(ctx.worktree_path, path, allow_missing_leaf=True)
            rel_norm = target.relative_to(ctx.worktree_path.resolve()).as_posix()
            existing_txt = target.read_text(encoding="utf-8") if target.is_file() else None
            ctx.policy.assert_write_allowed(
                role=role,
                rel_path=rel_norm,
                existing_file_content=existing_txt,
                new_file_content=content,
                require_prior_read=existing_txt is not None,
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            ctx.policy.record_file_read(role, rel_norm, content)

            _, diff_sha, changed_all = await ctx.workspace_manager.get_diff_against_base(
                ctx.worktree_path, ctx.base_commit_sha
            )
            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                await repo.invalidate_approvals_if_diff_changed(ctx.run_id, diff_sha)

            return (
                {
                    "path": rel_norm,
                    "bytes_written": len(content.encode("utf-8")),
                    "diff_sha256": diff_sha,
                    "all_changed_files": changed_all,
                },
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="write_file",
            side_effect=SideEffectClass.WORKSPACE_WRITE,
            args={"path": path, "content": content},
            handler=_impl,
        )

    async def _delete_file(path: str) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            target = resolve_safe_workspace_path(ctx.worktree_path, path)
            rel_norm = target.relative_to(ctx.worktree_path.resolve()).as_posix()
            existing_txt = target.read_text(encoding="utf-8") if target.is_file() else None
            ctx.policy.assert_write_allowed(
                role=role,
                rel_path=rel_norm,
                existing_file_content=existing_txt,
                new_file_content=None,
                require_prior_read=False,
            )
            if target.is_file():
                target.unlink()
            _, diff_sha, changed_all = await ctx.workspace_manager.get_diff_against_base(
                ctx.worktree_path, ctx.base_commit_sha
            )
            return (
                {"deleted_path": rel_norm, "diff_sha256": diff_sha, "all_changed_files": changed_all},
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="delete_file",
            side_effect=SideEffectClass.WORKSPACE_WRITE,
            args={"path": path},
            handler=_impl,
        )

    async def _execute_sandbox_category(
        tool_name: str, expected_category: str, profile_name: str, extra_args: list[str]
    ) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            profile = ctx.sandbox_runner.resolve_profile(
                profile_name,
                expected_category=expected_category,
                project_profiles=ctx.project_profiles,
            )
            res = await ctx.sandbox_runner.execute_profile(
                worktree_path=ctx.worktree_path,
                profile=profile,
                extra_args=extra_args,
            )
            combined_log = (
                f"Profile: {res.profile_name} (backend={res.isolation_backend})\n"
                f"Exit Code: {res.exit_code} | Timed Out: {res.timed_out} | Duration: {res.duration_ms}ms\n"
                f"--- STDOUT ---\n{res.stdout}\n"
                f"--- STDERR ---\n{res.stderr}\n"
            )
            stored = ctx.artifact_store.write_text_artifact(
                run_id=ctx.run_id,
                kind=f"{expected_category}_log",
                filename=f"{profile.name}.log",
                content=combined_log,
            )
            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                art_model = await repo.create_artifact(
                    run_id=ctx.run_id,
                    kind=f"{expected_category}_log",
                    name=stored.name,
                    storage_path=str(stored.storage_path),
                    content_sha256=stored.content_sha256,
                    size_bytes=stored.size_bytes,
                    metadata_json={
                        "profile": res.profile_name,
                        "exit_code": res.exit_code,
                        "timed_out": res.timed_out,
                        "duration_ms": res.duration_ms,
                    },
                )
                art_id = art_model.id

            return (
                {
                    "profile": res.profile_name,
                    "passed": res.exit_code == 0 and not res.timed_out,
                    "exit_code": res.exit_code,
                    "timed_out": res.timed_out,
                    "duration_ms": res.duration_ms,
                    "isolation_backend": res.isolation_backend,
                    "stdout_tail": res.stdout[-3500:],
                    "stderr_tail": res.stderr[-2500:],
                    "artifact_id": art_id,
                },
                [art_id],
            )

        return await gateway.execute(
            role=role,
            tool_name=tool_name,
            side_effect=SideEffectClass.SANDBOX_EXEC,
            args={"profile_name": profile_name, "extra_args": extra_args},
            handler=_impl,
        )

    async def _run_build(profile_name: str, extra_args: list[str] | None = None) -> str:
        return await _execute_sandbox_category("run_build", "build", profile_name, extra_args or [])

    async def _run_tests(profile_name: str, extra_args: list[str] | None = None) -> str:
        return await _execute_sandbox_category("run_tests", "test", profile_name, extra_args or [])

    async def _run_lint(profile_name: str, extra_args: list[str] | None = None) -> str:
        return await _execute_sandbox_category("run_lint", "lint", profile_name, extra_args or [])

    async def _read_artifact(artifact_id: str, max_chars: int = 8000) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                art = await repo.get_artifact(artifact_id)
                if art is None or art.run_id != ctx.run_id:
                    raise FileNotFoundError(f"Artifact {artifact_id!r} not found for this run.")
                storage_path = art.storage_path
                kind = art.kind
            text_info = ctx.artifact_store.read_artifact_text(storage_path, max_chars=max_chars)
            return ({"artifact_id": artifact_id, "kind": kind, **text_info}, [artifact_id])

        return await gateway.execute(
            role=role,
            tool_name="read_artifact",
            side_effect=SideEffectClass.READ_ONLY,
            args={"artifact_id": artifact_id, "max_chars": max_chars},
            handler=_impl,
        )

    async def _create_branch(branch_name: str) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            created = await ctx.workspace_manager.create_or_checkout_branch(
                ctx.worktree_path, branch_name
            )
            return ({"branch_name": created}, [])

        return await gateway.execute(
            role=role,
            tool_name="create_branch",
            side_effect=SideEffectClass.LOCAL_GIT_WRITE,
            args={"branch_name": branch_name},
            handler=_impl,
        )

    async def _git_commit(message: str) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            commit_sha = await ctx.workspace_manager.commit_all(ctx.worktree_path, message)
            _, diff_sha, changed_files = await ctx.workspace_manager.get_diff_against_base(
                ctx.worktree_path, ctx.base_commit_sha
            )
            return (
                {
                    "head_commit_sha": commit_sha,
                    "diff_sha256": diff_sha,
                    "changed_files": changed_files,
                },
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="git_commit",
            side_effect=SideEffectClass.LOCAL_GIT_WRITE,
            args={"message": message},
            handler=_impl,
        )

    async def _prepare_pull_request(title: str, body_markdown: str, head_branch: str) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            diff_text, diff_sha, changed_files = await ctx.workspace_manager.get_diff_against_base(
                ctx.worktree_path, ctx.base_commit_sha
            )
            head_sha = await ctx.workspace_manager.get_head_sha(ctx.worktree_path)
            draft_md = (
                f"# {title}\n\n"
                f"- **Base Branch:** `{ctx.base_branch}`\n"
                f"- **Head Branch:** `{head_branch}`\n"
                f"- **Commit SHA:** `{head_sha}`\n"
                f"- **Diff SHA-256:** `{diff_sha}`\n\n"
                f"{body_markdown}\n"
            )
            stored = ctx.artifact_store.write_text_artifact(
                run_id=ctx.run_id,
                kind="pr_draft",
                filename="pull_request_draft.md",
                content=draft_md,
            )
            diff_stored = ctx.artifact_store.write_text_artifact(
                run_id=ctx.run_id,
                kind="git_diff",
                filename="changes.diff",
                content=diff_text,
            )
            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                pr_art = await repo.create_artifact(
                    run_id=ctx.run_id,
                    kind="pr_draft",
                    name=stored.name,
                    storage_path=str(stored.storage_path),
                    content_sha256=stored.content_sha256,
                    size_bytes=stored.size_bytes,
                )
                diff_art = await repo.create_artifact(
                    run_id=ctx.run_id,
                    kind="git_diff",
                    name=diff_stored.name,
                    storage_path=str(diff_stored.storage_path),
                    content_sha256=diff_stored.content_sha256,
                    size_bytes=diff_stored.size_bytes,
                )
                art_ids = [pr_art.id, diff_art.id]

            return (
                {
                    "title": title,
                    "head_branch": head_branch,
                    "base_branch": ctx.base_branch,
                    "head_commit_sha": head_sha,
                    "diff_sha256": diff_sha,
                    "changed_files": changed_files,
                },
                art_ids,
            )

        return await gateway.execute(
            role=role,
            tool_name="prepare_pull_request",
            side_effect=SideEffectClass.LOCAL_GIT_WRITE,
            args={"title": title, "body_markdown": body_markdown, "head_branch": head_branch},
            handler=_impl,
        )

    async def _request_human_approval(
        pr_title: str, pr_body_markdown: str, head_branch: str
    ) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            _, diff_sha, changed_files = await ctx.workspace_manager.get_diff_against_base(
                ctx.worktree_path, ctx.base_commit_sha
            )
            head_sha = await ctx.workspace_manager.get_head_sha(ctx.worktree_path)
            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                approval = await repo.create_approval_request(
                    run_id=ctx.run_id,
                    target_repo=ctx.github_repo_full_name or str(ctx.repo_url_or_path),
                    base_branch=ctx.base_branch,
                    head_branch=head_branch,
                    head_commit_sha=head_sha,
                    diff_sha256=diff_sha,
                    pr_title=pr_title,
                    pr_body_markdown=pr_body_markdown,
                    changed_files=changed_files,
                    requested_actions=["push_branch", "create_pull_request"],
                )
                ctx.active_approval_id = approval.id
                approval_id = approval.id

            return (
                {
                    "approval_id": approval_id,
                    "status": "pending",
                    "head_commit_sha": head_sha,
                    "diff_sha256": diff_sha,
                    "changed_files": changed_files,
                },
                [],
            )

        return await gateway.execute(
            role=role,
            tool_name="request_human_approval",
            side_effect=SideEffectClass.APPROVAL_GATE,
            args={
                "pr_title": pr_title,
                "pr_body_markdown": pr_body_markdown,
                "head_branch": head_branch,
            },
            handler=_impl,
        )

    async def _push_branch(head_branch: str, remote: str = "origin") -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            _, current_diff_sha, _ = await ctx.workspace_manager.get_diff_against_base(
                ctx.worktree_path, ctx.base_commit_sha
            )
            current_head_sha = await ctx.workspace_manager.get_head_sha(ctx.worktree_path)
            idem_key = hashlib.sha256(
                f"{ctx.run_id}:push_branch:{head_branch}:{current_head_sha}".encode()
            ).hexdigest()

            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                existing_idem = await repo.get_idempotency_record(idem_key)
                if existing_idem is not None:
                    return ({**existing_idem.result_json, "idempotent_replay": True}, [])

                approval = (
                    await repo.get_approval(ctx.active_approval_id)
                    if ctx.active_approval_id
                    else None
                )
                ctx.policy.assert_valid_human_approval(
                    approval=approval,
                    expected_action="push_branch",
                    current_head_sha=current_head_sha,
                    current_diff_sha256=current_diff_sha,
                    target_branch=head_branch,
                )

            push_res = await ctx.github_adapter.push_approved_branch(
                worktree_path=ctx.worktree_path,
                head_commit_sha=current_head_sha,
                head_branch=head_branch,
                remote_name_or_url=remote,
            )
            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                await repo.save_idempotency_record(
                    key=idem_key,
                    run_id=ctx.run_id,
                    operation="push_branch",
                    result_json=push_res,
                )
            return (push_res, [])

        return await gateway.execute(
            role=role,
            tool_name="push_branch",
            side_effect=SideEffectClass.EXTERNAL_WRITE,
            args={"head_branch": head_branch, "remote": remote},
            handler=_impl,
        )

    async def _create_pull_request(title: str, body_markdown: str, head_branch: str) -> str:
        async def _impl() -> tuple[dict[str, Any], list[str]]:
            _, current_diff_sha, _ = await ctx.workspace_manager.get_diff_against_base(
                ctx.worktree_path, ctx.base_commit_sha
            )
            current_head_sha = await ctx.workspace_manager.get_head_sha(ctx.worktree_path)
            idem_key = hashlib.sha256(
                f"{ctx.run_id}:create_pr:{head_branch}:{current_head_sha}".encode()
            ).hexdigest()

            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                existing_idem = await repo.get_idempotency_record(idem_key)
                if existing_idem is not None:
                    return ({**existing_idem.result_json, "idempotent_replay": True}, [])

                approval = (
                    await repo.get_approval(ctx.active_approval_id)
                    if ctx.active_approval_id
                    else None
                )
                ctx.policy.assert_valid_human_approval(
                    approval=approval,
                    expected_action="create_pull_request",
                    current_head_sha=current_head_sha,
                    current_diff_sha256=current_diff_sha,
                    target_branch=head_branch,
                )

            pr_res = await ctx.github_adapter.create_pull_request(
                repo_full_name=ctx.github_repo_full_name or "",
                title=title,
                body=body_markdown,
                head_branch=head_branch,
                base_branch=ctx.base_branch,
                project_repo_full_name=ctx.github_repo_full_name,
            )
            async with ctx.db.session() as session:
                repo = DevSquadRepository(session, ctx.redactor)
                await repo.save_idempotency_record(
                    key=idem_key,
                    run_id=ctx.run_id,
                    operation="create_pull_request",
                    result_json=pr_res,
                )
            return (pr_res, [])

        return await gateway.execute(
            role=role,
            tool_name="create_pull_request",
            side_effect=SideEffectClass.EXTERNAL_WRITE,
            args={"title": title, "body_markdown": body_markdown, "head_branch": head_branch},
            handler=_impl,
        )

    return {
        "get_repository_info": StructuredTool.from_function(
            coroutine=_get_repository_info,
            name="get_repository_info",
            description="Read repository metadata, base branch, commit SHA, and manifest paths.",
            args_schema=EmptyArgs,
        ),
        "list_files": StructuredTool.from_function(
            coroutine=_list_files,
            name="list_files",
            description="List safe, non-ignored files inside the isolated workspace.",
            args_schema=ListFilesArgs,
        ),
        "read_file": StructuredTool.from_function(
            coroutine=_read_file,
            name="read_file",
            description="Read line-numbered source file contents. Must be called before patching an existing file.",
            args_schema=ReadFileArgs,
        ),
        "search_code": StructuredTool.from_function(
            coroutine=_search_code,
            name="search_code",
            description="Hybrid dense+sparse Qdrant Code RAG search with live working-tree overlay and citations.",
            args_schema=SearchCodeArgs,
        ),
        "search_text": StructuredTool.from_function(
            coroutine=_search_text,
            name="search_text",
            description="Exact case-insensitive keyword/identifier search across workspace files.",
            args_schema=SearchTextArgs,
        ),
        "find_symbol": StructuredTool.from_function(
            coroutine=_find_symbol,
            name="find_symbol",
            description="Locate AST/Tree-sitter class, function, method, or React component definitions.",
            args_schema=FindSymbolArgs,
        ),
        "inspect_dependencies": StructuredTool.from_function(
            coroutine=_inspect_dependencies,
            name="inspect_dependencies",
            description="Inspect Python and Node dependency manifests and scripts.",
            args_schema=EmptyArgs,
        ),
        "get_git_diff": StructuredTool.from_function(
            coroutine=_get_git_diff,
            name="get_git_diff",
            description="Get unified Git diff, SHA-256 hash, and changed files against base commit.",
            args_schema=EmptyArgs,
        ),
        "read_issue": StructuredTool.from_function(
            coroutine=_read_issue,
            name="read_issue",
            description="Fetch allowed GitHub Issue title, description, and labels.",
            args_schema=ReadIssueArgs,
        ),
        "apply_patch": StructuredTool.from_function(
            coroutine=_apply_patch,
            name="apply_patch",
            description="Atomically apply a unified diff patch to workspace files previously read via read_file.",
            args_schema=ApplyPatchArgs,
        ),
        "write_file": StructuredTool.from_function(
            coroutine=_write_file,
            name="write_file",
            description="Create a new file or overwrite a previously-read file inside the workspace.",
            args_schema=WriteFileArgs,
        ),
        "delete_file": StructuredTool.from_function(
            coroutine=_delete_file,
            name="delete_file",
            description="Delete an obsolete file inside the workspace.",
            args_schema=DeleteFileArgs,
        ),
        "run_build": StructuredTool.from_function(
            coroutine=_run_build,
            name="run_build",
            description="Run an allowlisted build profile inside the isolated sandbox.",
            args_schema=RunProfileArgs,
        ),
        "run_tests": StructuredTool.from_function(
            coroutine=_run_tests,
            name="run_tests",
            description="Run an allowlisted test suite profile inside the isolated sandbox.",
            args_schema=RunProfileArgs,
        ),
        "run_lint": StructuredTool.from_function(
            coroutine=_run_lint,
            name="run_lint",
            description="Run an allowlisted lint or type-check profile inside the isolated sandbox.",
            args_schema=RunProfileArgs,
        ),
        "read_artifact": StructuredTool.from_function(
            coroutine=_read_artifact,
            name="read_artifact",
            description="Read scrubbed build/test/lint artifact output by artifact_id.",
            args_schema=ReadArtifactArgs,
        ),
        "create_branch": StructuredTool.from_function(
            coroutine=_create_branch,
            name="create_branch",
            description="Create or switch to an isolated non-protected feature branch in the worktree.",
            args_schema=CreateBranchArgs,
        ),
        "git_commit": StructuredTool.from_function(
            coroutine=_git_commit,
            name="git_commit",
            description="Stage and commit verified workspace changes locally.",
            args_schema=GitCommitArgs,
        ),
        "prepare_pull_request": StructuredTool.from_function(
            coroutine=_prepare_pull_request,
            name="prepare_pull_request",
            description="Generate PR draft and diff artifacts with SHA-256 verification.",
            args_schema=PreparePullRequestArgs,
        ),
        "request_human_approval": StructuredTool.from_function(
            coroutine=_request_human_approval,
            name="request_human_approval",
            description="Create a pending human approval record bound to exact commit SHA and diff hash.",
            args_schema=RequestHumanApprovalArgs,
        ),
        "push_branch": StructuredTool.from_function(
            coroutine=_push_branch,
            name="push_branch",
            description="Push approved commit SHA to remote feature branch (requires verified human approval).",
            args_schema=PushBranchArgs,
        ),
        "create_pull_request": StructuredTool.from_function(
            coroutine=_create_pull_request,
            name="create_pull_request",
            description="Create a GitHub Pull Request (requires verified human approval).",
            args_schema=CreatePullRequestArgs,
        ),
    }
