"""Isolated Git worktree management, canonical path confinement, and unified patch application."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from unidiff import PatchedFile, PatchSet

from app.config import Settings
from app.domain.errors import DevSquadError, PathConfinementError


@dataclass(slots=True)
class PreparedWorkspace:
    """Metadata of an isolated per-run Git worktree."""

    source_repo_path: Path
    worktree_path: Path
    base_commit_sha: str
    base_branch: str


def resolve_safe_workspace_path(
    worktree_root: Path,
    relative_path: str,
    *,
    allow_missing_leaf: bool = False,
    forbid_git_dir: bool = True,
) -> Path:
    """Resolve a relative path inside worktree_root, blocking traversal, symlinks, and .git access."""
    root_real = worktree_root.resolve()
    cleaned = relative_path.strip()
    if not cleaned or cleaned.startswith("/") or cleaned.startswith("~"):
        raise PathConfinementError(f"Absolute or home-relative path forbidden: {relative_path!r}")

    norm_parts = Path(cleaned).parts
    if ".." in norm_parts:
        raise PathConfinementError(f"Parent directory traversal ('..') forbidden: {relative_path!r}")
    if forbid_git_dir and ".git" in norm_parts:
        raise PathConfinementError(f"Direct access to .git metadata forbidden: {relative_path!r}")

    candidate = root_real / cleaned

    # Walk ancestors to reject symlink escapes even before leaf exists
    cur = root_real
    for idx, part in enumerate(norm_parts):
        cur = cur / part
        is_last = idx == len(norm_parts) - 1
        if cur.is_symlink():
            target = cur.resolve()
            try:
                target.relative_to(root_real)
            except ValueError as exc:
                raise PathConfinementError(
                    f"Symlink escape outside workspace forbidden: {relative_path!r}"
                ) from exc
            if is_last:
                raise PathConfinementError(
                    f"Operating directly on symlinks is forbidden: {relative_path!r}"
                )
        elif not cur.exists() and not (is_last and allow_missing_leaf):
            # Parent folders may be created on write_file if allow_missing_leaf is True
            if not allow_missing_leaf:
                raise FileNotFoundError(f"Path does not exist in workspace: {relative_path}")

    resolved = candidate.resolve()
    try:
        resolved.relative_to(root_real)
    except ValueError as exc:
        raise PathConfinementError(
            f"Resolved path escapes workspace boundary: {relative_path!r}"
        ) from exc

    return resolved


async def _run_git(cwd: Path, args: list[str], *, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    merged_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C.UTF-8",
    }
    if env:
        merged_env.update(env)
    proc = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=str(cwd),
        env=merged_env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await proc.communicate()
    return (
        proc.returncode or 0,
        out_b.decode("utf-8", errors="replace").strip(),
        err_b.decode("utf-8", errors="replace").strip(),
    )


class WorkspaceManager:
    """Manages repository clones, Git commit pinning, isolated worktrees, diffs, and patches."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.repos_dir = (self.settings.workspace_root / "repos").resolve()
        self.worktrees_dir = (self.settings.workspace_root / "worktrees").resolve()
        self.projects_dir = (self.settings.workspace_root.parent / "projects").resolve()
        self.repos_dir.mkdir(parents=True, exist_ok=True)
        self.worktrees_dir.mkdir(parents=True, exist_ok=True)
        self.projects_dir.mkdir(parents=True, exist_ok=True)

    async def create_greenfield_project(
        self, name: str, *, description: str = "", default_branch: str = "main"
    ) -> Path:
        """Create a brand-new Git-initialized workspace directory for building apps/games from scratch."""
        import re

        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip().lower()).strip("-") or "new-project"
        target = (self.projects_dir / slug).resolve()
        suffix = 1
        while target.exists() and any(target.iterdir()):
            suffix += 1
            target = (self.projects_dir / f"{slug}-{suffix}").resolve()

        target.mkdir(parents=True, exist_ok=True)
        readme = (
            f"# {name}\n\n"
            f"{description or 'Greenfield software project created with DevSquad AI.'}\n"
        )
        (target / "README.md").write_text(readme, encoding="utf-8")
        (target / ".gitignore").write_text(
            "node_modules/\n.venv/\n__pycache__/\n.pytest_cache/\ndist/\n.env\n",
            encoding="utf-8",
        )
        await _run_git(target, ["init", "-b", default_branch])
        await _run_git(target, ["config", "user.name", "DevSquad AI"])
        await _run_git(target, ["config", "user.email", "agent@devsquad.local"])
        await _run_git(target, ["add", "-A"])
        await _run_git(target, ["commit", "-m", "chore: initialize greenfield project"])
        return target

    def validate_project_source(self, repo_url_or_path: str) -> tuple[bool, Path | str]:
        """Validate either an allowed https GitHub URL or an allowed canonical local directory."""
        cleaned = repo_url_or_path.strip()
        if cleaned.startswith("https://github.com/") or cleaned.startswith("git@github.com:"):
            return True, cleaned

        local_path = Path(cleaned).expanduser().resolve()
        if not local_path.is_dir():
            raise PathConfinementError(f"Local workspace directory does not exist: {cleaned}")

        allowed = False
        for allowed_root in self.settings.allowed_local_root_paths:
            try:
                local_path.relative_to(allowed_root)
                allowed = True
                break
            except ValueError:
                continue

        if not allowed:
            raise PathConfinementError(
                f"Local path {local_path} is outside configured ALLOWED_LOCAL_ROOTS."
            )
        return False, local_path

    async def ensure_git_repo(self, project_id: str, repo_url_or_path: str, default_branch: str = "main") -> Path:
        """Clone/fetch remote repo or ensure local repo has a valid Git history for worktree isolation."""
        is_remote, validated = self.validate_project_source(repo_url_or_path)
        if is_remote:
            target = self.repos_dir / project_id
            if not (target / ".git").exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                code, _, err = await _run_git(self.repos_dir, ["clone", str(validated), str(target)])
                if code != 0:
                    raise DevSquadError(f"Failed to clone repository: {err}", code="git_clone_failed")
            else:
                await _run_git(target, ["fetch", "--all", "--prune"])
            return target

        local_src = Path(validated)
        if (local_src / ".git").exists():
            return local_src

        # Copy non-git fixture directory into managed repos_dir once; preserve subsequent commits!
        managed_copy = self.repos_dir / f"local_{project_id}"
        if (managed_copy / ".git").exists():
            return managed_copy
        if managed_copy.exists():
            shutil.rmtree(managed_copy)
        shutil.copytree(local_src, managed_copy)
        await _run_git(managed_copy, ["init", "-b", default_branch])
        await _run_git(managed_copy, ["config", "user.name", "DevSquad Baseline"])
        await _run_git(managed_copy, ["config", "user.email", "baseline@devsquad.local"])
        await _run_git(managed_copy, ["add", "-A"])
        code, _, err = await _run_git(managed_copy, ["commit", "-m", "chore: baseline snapshot"])
        if code != 0:
            raise DevSquadError(f"Failed to initialize baseline git snapshot: {err}")
        return managed_copy

    async def get_branch_head_sha(self, repo_path: Path, branch: str = "HEAD") -> str:
        for ref in (branch, f"origin/{branch}", "HEAD"):
            code, sha, _ = await _run_git(repo_path, ["rev-parse", ref])
            if code == 0 and sha:
                return sha
        raise DevSquadError(f"Unable to resolve Git revision for branch {branch!r}")

    async def create_isolated_worktree(
        self,
        *,
        run_id: str,
        project_id: str,
        repo_url_or_path: str,
        base_branch: str = "main",
        reuse_existing: bool = True,
    ) -> PreparedWorkspace:
        repo_path = await self.ensure_git_repo(project_id, repo_url_or_path, base_branch)
        base_sha = await self.get_branch_head_sha(repo_path, base_branch)
        wt_path = (self.worktrees_dir / run_id).resolve()
        if reuse_existing and (wt_path / ".git").exists():
            head_sha = await self.get_head_sha(wt_path)
            return PreparedWorkspace(
                source_repo_path=repo_path,
                worktree_path=wt_path,
                base_commit_sha=head_sha,
                base_branch=base_branch,
            )
        if wt_path.exists():
            await _run_git(repo_path, ["worktree", "remove", "--force", str(wt_path)])
            shutil.rmtree(wt_path, ignore_errors=True)

        code, _, err = await _run_git(repo_path, ["worktree", "add", "--detach", str(wt_path), base_sha])
        if code != 0:
            raise DevSquadError(f"Failed to create isolated git worktree: {err}", code="worktree_failed")

        await _run_git(wt_path, ["config", "user.name", "DevSquad AI"])
        await _run_git(wt_path, ["config", "user.email", "agent@devsquad.local"])
        return PreparedWorkspace(
            source_repo_path=repo_path,
            worktree_path=wt_path,
            base_commit_sha=base_sha,
            base_branch=base_branch,
        )

    async def get_diff_against_base(
        self, worktree_path: Path, base_commit_sha: str
    ) -> tuple[str, str, list[str]]:
        """Return (unified_diff, sha256_of_diff, changed_file_paths) including untracked new files."""
        # Stage intent-to-add on untracked eligible files temporarily via git status + git diff
        _, untracked_out, _ = await _run_git(
            worktree_path, ["ls-files", "--others", "--exclude-standard"]
        )
        ignored_prefixes = (".pytest_cache/", "__pycache__/", ".mypy_cache/", ".ruff_cache/")
        untracked = [
            line.strip()
            for line in untracked_out.splitlines()
            if line.strip()
            and not line.strip().startswith(ignored_prefixes)
            and "/__pycache__/" not in line
        ]

        _, tracked_diff, _ = await _run_git(worktree_path, ["diff", "--no-ext-diff", base_commit_sha])
        extra_chunks: list[str] = []
        for rel in sorted(untracked):
            safe_file = resolve_safe_workspace_path(worktree_path, rel)
            if safe_file.is_file():
                body = safe_file.read_text(encoding="utf-8", errors="replace")
                lines = body.splitlines()
                plus_lines = "\n".join(f"+{ln}" for ln in lines)
                header = (
                    f"diff --git a/{rel} b/{rel}\n"
                    f"new file mode 100644\n"
                    f"--- /dev/null\n"
                    f"+++ b/{rel}\n"
                    f"@@ -0,0 +1,{len(lines)} @@\n"
                    f"{plus_lines}"
                )
                extra_chunks.append(header)

        combined_diff = "\n".join(part for part in [tracked_diff, *extra_chunks] if part).strip()
        diff_hash = hashlib.sha256(combined_diff.encode("utf-8")).hexdigest()

        _, changed_tracked_out, _ = await _run_git(
            worktree_path, ["diff", "--name-only", base_commit_sha]
        )
        changed_files = sorted(
            {
                *[ln.strip() for ln in changed_tracked_out.splitlines() if ln.strip()],
                *untracked,
            }
        )
        return combined_diff, diff_hash, changed_files

    def apply_unified_patch(self, worktree_path: Path, patch_text: str) -> list[str]:
        """Validate and atomically apply a unified diff patch inside worktree_path."""
        try:
            patch_set = PatchSet(patch_text)
        except Exception as exc:
            raise DevSquadError(f"Malformed unified diff patch: {exc}", code="invalid_patch") from exc

        if not patch_set:
            raise DevSquadError("Unified diff patch contained zero file changes.", code="empty_patch")

        staged_writes: list[tuple[Path, str | None]] = []
        touched_rel_paths: list[str] = []

        for patched_file in patch_set:
            rel_path = (
                patched_file.path
                if not patched_file.path.startswith(("a/", "b/"))
                else patched_file.path[2:]
            )
            target = resolve_safe_workspace_path(
                worktree_path,
                rel_path,
                allow_missing_leaf=patched_file.is_added_file,
            )
            touched_rel_paths.append(rel_path)

            if patched_file.is_removed_file:
                staged_writes.append((target, None))
                continue

            orig_lines: list[str] = []
            if not patched_file.is_added_file:
                if not target.is_file():
                    raise DevSquadError(
                        f"Cannot patch missing file {rel_path}", code="patch_target_missing"
                    )
                orig_lines = target.read_text(encoding="utf-8").splitlines()

            new_lines = self._apply_hunks_to_lines(rel_path, orig_lines, patched_file)
            trailing_nl = "\n" if new_lines else ""
            staged_writes.append((target, "\n".join(new_lines) + trailing_nl))

        # Commit all file writes atomically after all hunks succeeded
        for target_path, content in staged_writes:
            if content is None:
                if target_path.exists():
                    target_path.unlink()
            else:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                target_path.write_text(content, encoding="utf-8")

        return touched_rel_paths

    def _apply_hunks_to_lines(self, rel_path: str, orig_lines: list[str], patched_file: PatchedFile) -> list[str]:
        result: list[str] = []
        cursor = 0
        for hunk in patched_file:
            expected_start = max(0, hunk.source_start - 1)
            # Locate hunk context at expected_start or within a small +/- 10 line fuzz window
            expected_source = [
                line.value.rstrip("\r\n") for line in hunk if line.is_context or line.is_removed
            ]
            match_idx = self._locate_subsequence(orig_lines, expected_source, expected_start, cursor)
            if match_idx is None:
                raise DevSquadError(
                    f"Patch hunk context mismatch in {rel_path} near line {hunk.source_start}",
                    code="patch_context_mismatch",
                )
            result.extend(orig_lines[cursor:match_idx])
            for line in hunk:
                if line.is_context or line.is_added:
                    result.append(line.value.rstrip("\r\n"))
            cursor = match_idx + len(expected_source)

        result.extend(orig_lines[cursor:])
        return result

    @staticmethod
    def _locate_subsequence(
        haystack: list[str], needle: list[str], preferred: int, min_idx: int
    ) -> int | None:
        if not needle:
            return min(max(preferred, min_idx), len(haystack))
        n = len(needle)
        candidates = [preferred] + [
            preferred + delta for delta in range(-12, 13) if delta != 0
        ]
        for idx in candidates:
            if idx < min_idx or idx + n > len(haystack):
                continue
            if haystack[idx : idx + n] == needle:
                return idx
        return None

    async def create_or_checkout_branch(self, worktree_path: Path, branch_name: str) -> str:
        if not branch_name or ".." in branch_name or branch_name in {"main", "master", "production"}:
            raise PathConfinementError(
                f"Protected or invalid target branch name forbidden: {branch_name!r}"
            )
        code, _, err = await _run_git(worktree_path, ["checkout", "-B", branch_name])
        if code != 0:
            raise DevSquadError(f"Failed to create branch {branch_name}: {err}", code="git_branch_error")
        return branch_name

    async def commit_all(self, worktree_path: Path, message: str) -> str:
        await _run_git(worktree_path, ["add", "-A"])
        code, status_out, _ = await _run_git(worktree_path, ["status", "--porcelain"])
        if code == 0 and not status_out.strip():
            _, head_sha, _ = await _run_git(worktree_path, ["rev-parse", "HEAD"])
            return head_sha
        code, _, err = await _run_git(worktree_path, ["commit", "-m", message])
        if code != 0:
            raise DevSquadError(f"Git commit failed: {err}", code="git_commit_failed")
        _, head_sha, _ = await _run_git(worktree_path, ["rev-parse", "HEAD"])
        return head_sha

    async def get_head_sha(self, worktree_path: Path) -> str:
        code, sha, err = await _run_git(worktree_path, ["rev-parse", "HEAD"])
        if code != 0:
            raise DevSquadError(f"Failed to read HEAD SHA: {err}")
        return sha

    async def sync_worktree_to_main_repo(
        self,
        *,
        worktree_path: Path,
        project_id: str,
        repo_url_or_path: str,
        base_branch: str = "main",
    ) -> str:
        """Promote verified worktree HEAD into the local project's main branch & working tree."""
        is_remote, _ = self.validate_project_source(repo_url_or_path)
        if is_remote:
            return await self.get_head_sha(worktree_path)

        repo_path = await self.ensure_git_repo(project_id, repo_url_or_path, base_branch)
        head_sha = await self.get_head_sha(worktree_path)

        # Advance base_branch ref in repo_path and reset its working tree if checked out
        _, current_branch, _ = await _run_git(repo_path, ["symbolic-ref", "--short", "HEAD"])
        if current_branch == base_branch:
            await _run_git(repo_path, ["reset", "--hard", head_sha])
        else:
            await _run_git(repo_path, ["branch", "-f", base_branch, head_sha])
        return head_sha
