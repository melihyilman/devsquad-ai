"""GitHub REST v3 and authenticated Git push adapter with strict repo allowlist and zero secret leakage."""

from __future__ import annotations

import asyncio
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings
from app.domain.errors import DevSquadError, PolicyViolationError
from app.observability.redaction import SecretRedactor


class GitHubAdapter:
    """Handles external GitHub Issue reads, idempotent PR checks/creation, and ephemeral-auth pushes."""

    def __init__(self, settings: Settings, redactor: SecretRedactor | None = None) -> None:
        self.settings = settings
        self.redactor = redactor or SecretRedactor(settings.collect_secret_values())

    def assert_repo_permitted(self, repo_full_name: str, *, project_repo_full_name: str | None = None) -> None:
        normalized = repo_full_name.strip().lower()
        if not normalized or "/" not in normalized:
            raise PolicyViolationError(f"Invalid GitHub repository identifier: {repo_full_name!r}")

        allowlist = self.settings.github_allowed_repo_set
        if allowlist and normalized not in allowlist:
            raise PolicyViolationError(
                f"Repository {repo_full_name!r} is not in GITHUB_ALLOWED_REPOS."
            )
        if project_repo_full_name and normalized != project_repo_full_name.strip().lower():
            raise PolicyViolationError(
                f"Cross-repository write forbidden: run belongs to {project_repo_full_name!r}, not {repo_full_name!r}."
            )

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "DevSquad-AI/0.1",
        }
        if self.settings.github_token:
            token = self.settings.github_token.get_secret_value().strip()
            if token:
                headers["Authorization"] = f"Bearer {token}"
        return headers

    async def read_issue(self, repo_full_name: str, issue_number: int) -> dict[str, Any]:
        self.assert_repo_permitted(repo_full_name)
        url = f"{self.settings.github_api_base_url.rstrip('/')}/repos/{repo_full_name}/issues/{issue_number}"
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(url, headers=self._headers())
            if resp.status_code >= 400:
                raise DevSquadError(
                    f"GitHub Issue read failed ({resp.status_code}): {self.redactor.redact_text(resp.text[:300])}",
                    code="github_issue_read_failed",
                )
            data = resp.json()
            return {
                "number": data.get("number"),
                "title": data.get("title", ""),
                "body": data.get("body") or "",
                "state": data.get("state", ""),
                "labels": [lbl.get("name", "") for lbl in data.get("labels", []) if isinstance(lbl, dict)],
                "html_url": data.get("html_url", ""),
            }

    async def find_existing_pull_request(
        self, *, repo_full_name: str, head_branch: str, base_branch: str
    ) -> dict[str, Any] | None:
        owner = repo_full_name.split("/", 1)[0]
        url = f"{self.settings.github_api_base_url.rstrip('/')}/repos/{repo_full_name}/pulls"
        params = {"state": "open", "head": f"{owner}:{head_branch}", "base": base_branch}
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(url, headers=self._headers(), params=params)
            if resp.status_code >= 400:
                return None
            items = resp.json()
            if isinstance(items, list) and items:
                pr = items[0]
                return {
                    "number": pr.get("number"),
                    "html_url": pr.get("html_url"),
                    "state": pr.get("state"),
                    "already_existed": True,
                }
        return None

    async def create_pull_request(
        self,
        *,
        repo_full_name: str,
        title: str,
        body: str,
        head_branch: str,
        base_branch: str,
        project_repo_full_name: str | None = None,
    ) -> dict[str, Any]:
        self.assert_repo_permitted(repo_full_name, project_repo_full_name=project_repo_full_name)
        if not self.settings.github_token or not self.settings.github_token.get_secret_value().strip():
            raise DevSquadError(
                "GITHUB_TOKEN is not configured; cannot create remote GitHub pull request.",
                code="github_token_missing",
            )

        # Idempotency check: reuse existing open PR for same head -> base if retry occurred
        existing = await self.find_existing_pull_request(
            repo_full_name=repo_full_name, head_branch=head_branch, base_branch=base_branch
        )
        if existing is not None:
            return existing

        url = f"{self.settings.github_api_base_url.rstrip('/')}/repos/{repo_full_name}/pulls"
        payload = {
            "title": title,
            "body": body,
            "head": head_branch,
            "base": base_branch,
        }
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(url, headers=self._headers(), json=payload)
            if resp.status_code >= 400:
                raise DevSquadError(
                    f"GitHub PR creation failed ({resp.status_code}): {self.redactor.redact_text(resp.text[:400])}",
                    code="github_pr_create_failed",
                )
            pr = resp.json()
            return {
                "number": pr.get("number"),
                "html_url": pr.get("html_url"),
                "state": pr.get("state"),
                "already_existed": False,
            }

    async def push_approved_branch(
        self,
        *,
        worktree_path: Path,
        head_commit_sha: str,
        head_branch: str,
        remote_name_or_url: str = "origin",
    ) -> dict[str, Any]:
        """Push exact approved commit SHA to head_branch without force-push or token persistence."""
        if head_branch in {"main", "master", "production"}:
            raise PolicyViolationError(f"Refusing to push to protected branch {head_branch!r}.")

        askpass_file: str | None = None
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "GIT_TERMINAL_PROMPT": "0",
        }
        try:
            if self.settings.github_token and self.settings.github_token.get_secret_value().strip():
                fd, askpass_file = tempfile.mkstemp(prefix="devsquad_askpass_", suffix=".sh")
                os.close(fd)
                script = (
                    "#!/bin/sh\n"
                    'case "$1" in\n'
                    '  *Username*) echo "x-access-token" ;;\n'
                    '  *) echo "$DEVSQUAD_EPHEMERAL_GH_TOKEN" ;;\n'
                    "esac\n"
                )
                Path(askpass_file).write_text(script, encoding="utf-8")
                os.chmod(askpass_file, stat.S_IRWXU)
                env["GIT_ASKPASS"] = askpass_file
                env["DEVSQUAD_EPHEMERAL_GH_TOKEN"] = self.settings.github_token.get_secret_value().strip()

            refspec = f"{head_commit_sha}:refs/heads/{head_branch}"
            proc = await asyncio.create_subprocess_exec(
                "git",
                "push",
                "--porcelain",
                remote_name_or_url,
                refspec,
                cwd=str(worktree_path),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out_b, err_b = await proc.communicate()
            if (proc.returncode or 0) != 0:
                err_msg = self.redactor.redact_text(err_b.decode("utf-8", errors="replace"))
                raise DevSquadError(f"Git push failed: {err_msg}", code="git_push_failed")

            return {
                "pushed_branch": head_branch,
                "commit_sha": head_commit_sha,
                "remote": self.redactor.redact_text(remote_name_or_url),
                "output": self.redactor.redact_text(out_b.decode("utf-8", errors="replace")[:500]),
            }
        finally:
            if askpass_file and os.path.exists(askpass_file):
                os.remove(askpass_file)
