"""Hardened sandbox runner executing allowlisted build/test/lint profiles without shell injection."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings
from app.domain.errors import PolicyViolationError, SandboxExecutionError
from app.observability.redaction import SecretRedactor


@dataclass(frozen=True, slots=True)
class ExecutionProfile:
    """Allowlisted, non-shell execution profile."""

    name: str
    category: str  # "test" | "build" | "lint"
    runtime: str  # "python" | "node"
    argv: tuple[str, ...]
    working_subdir: str = "."


@dataclass(slots=True)
class SandboxRunResult:
    """Verified outcome of an isolated sandbox command execution."""

    profile_name: str
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    isolation_backend: str = "docker"


# Built-in safe argv profiles (zero arbitrary shell interpolation)
BUILTIN_PROFILES: dict[str, ExecutionProfile] = {
    "python_pytest": ExecutionProfile(
        name="python_pytest",
        category="test",
        runtime="python",
        argv=("python3", "-m", "pytest", "-q", "--tb=short"),
    ),
    "python_pytest_backend": ExecutionProfile(
        name="python_pytest_backend",
        category="test",
        runtime="python",
        argv=("python3", "-m", "pytest", "-q", "--tb=short"),
        working_subdir="backend",
    ),
    "python_compile_check": ExecutionProfile(
        name="python_compile_check",
        category="build",
        runtime="python",
        argv=("python3", "-m", "compileall", "-q", "."),
    ),
    "python_ruff": ExecutionProfile(
        name="python_ruff",
        category="lint",
        runtime="python",
        argv=("python3", "-m", "ruff", "check", "."),
    ),
    "node_test": ExecutionProfile(
        name="node_test",
        category="test",
        runtime="node",
        argv=("npm", "test", "--", "--run"),
    ),
    "node_test_frontend": ExecutionProfile(
        name="node_test_frontend",
        category="test",
        runtime="node",
        argv=("npm", "test", "--", "--run"),
        working_subdir="frontend",
    ),
    "node_build": ExecutionProfile(
        name="node_build",
        category="build",
        runtime="node",
        argv=("npm", "run", "build"),
    ),
    "node_build_frontend": ExecutionProfile(
        name="node_build_frontend",
        category="build",
        runtime="node",
        argv=("npm", "run", "build"),
        working_subdir="frontend",
    ),
    "node_typecheck_frontend": ExecutionProfile(
        name="node_typecheck_frontend",
        category="lint",
        runtime="node",
        argv=("npx", "--no-install", "tsc", "--noEmit"),
        working_subdir="frontend",
    ),
}

_FORBIDDEN_ARG_CHARS = {";", "|", "&", "`", "$", ">", "<", "\n", "\r", "\x00"}


def validate_safe_extra_args(extra_args: list[str] | None) -> list[str]:
    """Allow safe relative test file targets or `-k` filter identifiers while blocking injection."""
    if not extra_args:
        return []
    if len(extra_args) > 8:
        raise PolicyViolationError("Too many extra profile arguments (max 8).")

    validated: list[str] = []
    for arg in extra_args:
        if any(ch in arg for ch in _FORBIDDEN_ARG_CHARS):
            raise PolicyViolationError(f"Forbidden shell/metacharacter in sandbox argument: {arg!r}")
        if arg.startswith("-") and arg not in {"-k", "-v", "-q", "--maxfail=1"}:
            raise PolicyViolationError(f"Disallowed flag in sandbox profile execution: {arg!r}")
        if ".." in Path(arg).parts or arg.startswith("/"):
            raise PolicyViolationError(f"Path traversal or absolute path forbidden in arg: {arg!r}")
        validated.append(arg)
    return validated


class SandboxRunner:
    """Runs allowlisted ExecutionProfiles in hardened Docker containers or restricted subprocesses."""

    def __init__(self, settings: Settings, redactor: SecretRedactor | None = None) -> None:
        self.settings = settings
        self.redactor = redactor or SecretRedactor(settings.collect_secret_values())

    def resolve_profile(
        self,
        profile_name: str,
        *,
        expected_category: str,
        project_profiles: dict[str, dict] | None = None,
    ) -> ExecutionProfile:
        profile: ExecutionProfile | None = BUILTIN_PROFILES.get(profile_name)
        if profile is None and project_profiles and profile_name in project_profiles:
            spec = project_profiles[profile_name]
            argv = tuple(str(x) for x in spec.get("argv", []))
            if not argv or argv[0] not in {"python3", "pytest", "ruff", "mypy", "npm", "pnpm", "npx"}:
                raise PolicyViolationError(f"Project profile {profile_name!r} uses non-allowlisted binary.")
            profile = ExecutionProfile(
                name=profile_name,
                category=str(spec.get("category", expected_category)),
                runtime=str(spec.get("runtime", "python")),
                argv=argv,
                working_subdir=str(spec.get("working_subdir", ".")),
            )

        if profile is None:
            raise PolicyViolationError(
                f"Unknown execution profile {profile_name!r}. Allowed: {sorted(BUILTIN_PROFILES)}"
            )
        if profile.category != expected_category:
            raise PolicyViolationError(
                f"Profile {profile_name!r} has category {profile.category!r}, expected {expected_category!r}."
            )
        return profile

    async def execute_profile(
        self,
        *,
        worktree_path: Path,
        profile: ExecutionProfile,
        extra_args: list[str] | None = None,
        timeout_seconds: int | None = None,
    ) -> SandboxRunResult:
        safe_extra = validate_safe_extra_args(extra_args)
        cwd = (worktree_path / profile.working_subdir).resolve()
        try:
            cwd.relative_to(worktree_path.resolve())
        except ValueError as exc:
            raise PolicyViolationError("Profile working_subdir escapes worktree.") from exc

        if not cwd.is_dir():
            raise SandboxExecutionError(
                f"Profile working directory {profile.working_subdir!r} does not exist in workspace."
            )

        effective_timeout = timeout_seconds or self.settings.sandbox_timeout_seconds
        if self.settings.sandbox_mode == "docker":
            return await asyncio.to_thread(
                self._run_in_docker,
                worktree_path=worktree_path.resolve(),
                working_subdir=profile.working_subdir,
                profile=profile,
                extra_args=safe_extra,
                timeout_seconds=effective_timeout,
            )
        return await self._run_restricted_subprocess(
            cwd=cwd,
            profile=profile,
            extra_args=safe_extra,
            timeout_seconds=effective_timeout,
        )

    def _run_in_docker(
        self,
        *,
        worktree_path: Path,
        working_subdir: str,
        profile: ExecutionProfile,
        extra_args: list[str],
        timeout_seconds: int,
    ) -> SandboxRunResult:
        import docker
        from docker.errors import DockerException

        image = (
            self.settings.sandbox_python_image
            if profile.runtime == "python"
            else self.settings.sandbox_node_image
        )
        cmd = [*profile.argv, *extra_args]
        container_workdir = (
            "/workspace" if working_subdir in {".", ""} else f"/workspace/{working_subdir.strip('/')}"
        )
        started = time.perf_counter()
        try:
            client = docker.from_env()
            container = client.containers.run(
                image=image,
                entrypoint=cmd[0],
                command=cmd[1:],
                working_dir=container_workdir,
                user="10001:10001",
                read_only=True,
                network_mode=self.settings.sandbox_network_policy,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
                pids_limit=128,
                mem_limit=self.settings.sandbox_memory_limit,
                nano_cpus=int(self.settings.sandbox_cpu_limit * 1_000_000_000),
                tmpfs={"/tmp": "rw,noexec,nosuid,size=256m"},
                volumes={str(worktree_path): {"bind": "/workspace", "mode": "rw"}},
                environment={
                    "HOME": "/tmp",
                    "TMPDIR": "/tmp",
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "CI": "true",
                },
                detach=True,
            )
        except DockerException as exc:
            raise SandboxExecutionError(
                f"Hardened Docker sandbox unavailable: {exc}", code="docker_unavailable"
            ) from exc

        timed_out = False
        try:
            wait_res = container.wait(timeout=timeout_seconds)
            exit_code = int(wait_res.get("StatusCode", 1))
        except Exception:
            timed_out = True
            exit_code = 124
            try:
                container.kill()
            except Exception:
                pass
        finally:
            try:
                stdout_b = container.logs(stdout=True, stderr=False)
                stderr_b = container.logs(stdout=False, stderr=True)
            except Exception:
                stdout_b, stderr_b = b"", b""
            try:
                container.remove(force=True)
            except Exception:
                pass

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return SandboxRunResult(
            profile_name=profile.name,
            exit_code=exit_code,
            stdout=self.redactor.redact_text(stdout_b.decode("utf-8", errors="replace")),
            stderr=self.redactor.redact_text(stderr_b.decode("utf-8", errors="replace")),
            duration_ms=elapsed_ms,
            timed_out=timed_out,
            isolation_backend="docker",
        )

    async def _run_restricted_subprocess(
        self,
        *,
        cwd: Path,
        profile: ExecutionProfile,
        extra_args: list[str],
        timeout_seconds: int,
    ) -> SandboxRunResult:
        """Execute argv with shell=False, scrubbed secret-free env, and process-group kill on timeout."""
        argv = list(profile.argv)
        if argv[0] == "python3":
            argv[0] = sys.executable
        argv.extend(extra_args)

        import shutil
        import tempfile

        sandbox_tmp = Path(tempfile.mkdtemp(prefix="devsquad_sbx_"))

        # Scrubbed minimal environment — ZERO API keys, GitHub tokens, or DB URLs inherited
        scrubbed_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
            "HOME": str(sandbox_tmp),
            "TMPDIR": str(sandbox_tmp),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPYCACHEPREFIX": str(sandbox_tmp / "pycache"),
            "PYTHONUNBUFFERED": "1",
            "CI": "true",
            "NODE_ENV": "test",
            "NO_COLOR": "1",
        }

        started = time.perf_counter()
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd),
                env=scrubbed_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )

            timed_out = False
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
                exit_code = proc.returncode if proc.returncode is not None else 0
            except TimeoutError:
                timed_out = True
                exit_code = 124
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                out_b, err_b = await proc.communicate()
        finally:
            shutil.rmtree(sandbox_tmp, ignore_errors=True)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return SandboxRunResult(
            profile_name=profile.name,
            exit_code=exit_code,
            stdout=self.redactor.redact_text(out_b.decode("utf-8", errors="replace")),
            stderr=self.redactor.redact_text(err_b.decode("utf-8", errors="replace")),
            duration_ms=elapsed_ms,
            timed_out=timed_out,
            isolation_backend="local_restricted",
        )
