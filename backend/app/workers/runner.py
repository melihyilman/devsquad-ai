"""ARQ + local async background worker dispatcher for repository indexing and LangGraph runs."""

from __future__ import annotations

import asyncio
from typing import Any

from arq.connections import RedisSettings

from app.config import Settings, get_settings
from app.execution.workspace import WorkspaceManager
from app.integrations.llm_factory import LLMFactory
from app.observability.logging import configure_logging, get_logger
from app.orchestration.graph import DevSquadOrchestrator
from app.persistence.db import DatabaseManager
from app.persistence.repositories import DevSquadRepository
from app.retrieval.service import CodeRetrievalService
from app.workers.bus import RunEventBus

logger = get_logger("devsquad.worker")


class BackgroundJobDispatcher:
    """Dispatches long-running indexing and workflow jobs via ARQ/Redis or managed asyncio tasks."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: DatabaseManager,
        retrieval: CodeRetrievalService,
        orchestrator: DevSquadOrchestrator,
        event_bus: RunEventBus,
    ) -> None:
        self.settings = settings
        self.db = db
        self.retrieval = retrieval
        self.orchestrator = orchestrator
        self.event_bus = event_bus
        self._arq_pool: Any = None
        self._background_tasks: set[asyncio.Task[Any]] = set()

    async def _get_arq_pool(self) -> Any | None:
        if self.settings.use_in_memory_queue:
            return None
        if self._arq_pool is not None:
            return self._arq_pool
        try:
            from arq import create_pool

            pool = await create_pool(RedisSettings.from_dsn(self.settings.redis_url))
            self._arq_pool = pool
            return pool
        except Exception:
            return None

    def _spawn_local_task(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def dispatch_index_project(self, project_id: str, index_id: str) -> str:
        pool = await self._get_arq_pool()
        if pool is not None:
            job = await pool.enqueue_job("arq_index_project", project_id, index_id)
            return str(job.job_id) if job else index_id

        self._spawn_local_task(self.run_index_project_inline(project_id, index_id))
        return f"local-idx-{index_id[:8]}"

    async def dispatch_workflow_run(
        self,
        *,
        run_id: str,
        thread_id: str,
        initial_state: dict[str, Any] | None = None,
        resume_value: Any = None,
    ) -> str:
        pool = await self._get_arq_pool()
        if pool is not None:
            job = await pool.enqueue_job(
                "arq_execute_workflow", run_id, thread_id, initial_state, resume_value
            )
            return str(job.job_id) if job else run_id

        self._spawn_local_task(
            self.orchestrator.execute_or_resume(
                run_id=run_id,
                thread_id=thread_id,
                initial_state=initial_state,  # type: ignore[arg-type]
                resume_value=resume_value,
            )
        )
        return f"local-run-{run_id[:8]}"

    async def run_index_project_inline(self, project_id: str, index_id: str) -> None:
        ws_mgr = WorkspaceManager(self.settings)
        try:
            async with self.db.session() as session:
                repo = DevSquadRepository(session)
                project = await repo.get_project(project_id)
                if project is None:
                    return
                prev_rev = await repo.get_latest_index_revision(project_id, ready_only=True)
                prev_hashes = prev_rev.file_hashes if prev_rev else None

            repo_path = await ws_mgr.ensure_git_repo(
                project.id, project.repo_url_or_path, project.default_branch
            )
            rev_sha = await ws_mgr.get_branch_head_sha(repo_path, project.default_branch)
            summary = await self.retrieval.index_repository(
                repo_root=repo_path,
                project_id=project.id,
                repository_id=project.id,
                revision_id=rev_sha,
                previous_file_hashes=prev_hashes,
            )
            async with self.db.session() as session:
                repo = DevSquadRepository(session)
                idx = await repo.get_latest_index_revision(project_id)
                if idx is not None and idx.id == index_id:
                    idx.revision_id = rev_sha
                await repo.complete_index_revision(
                    index_id,
                    file_count=summary.total_eligible_files,
                    chunk_count=summary.upserted_chunks,
                    file_hashes=summary.file_hashes,
                )
        except Exception as exc:
            logger.error("index_project_failed", project_id=project_id, error=str(exc))
            async with self.db.session() as session:
                repo = DevSquadRepository(session)
                await repo.fail_index_revision(index_id, str(exc))

    async def wait_for_idle(self, timeout: float = 30.0) -> None:
        """Helper for deterministic tests to await pending inline background tasks."""
        if self._background_tasks:
            await asyncio.wait(self._background_tasks, timeout=timeout)

    async def close(self) -> None:
        if self._arq_pool is not None:
            await self._arq_pool.close()
            self._arq_pool = None


# --- Standalone ARQ Worker Entrypoints (`uv run arq app.workers.runner.WorkerSettings`) ---

async def arq_startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings)
    db = DatabaseManager(settings.database_url)
    retrieval = CodeRetrievalService(settings)
    event_bus = RunEventBus(settings)
    llm_factory = LLMFactory(settings)
    orchestrator = DevSquadOrchestrator(
        settings=settings,
        db=db,
        retrieval_service=retrieval,
        llm_factory=llm_factory,
        broadcaster=event_bus.publish_event,
        cancel_checker=event_bus.is_cancelled,
    )
    dispatcher = BackgroundJobDispatcher(
        settings=settings,
        db=db,
        retrieval=retrieval,
        orchestrator=orchestrator,
        event_bus=event_bus,
    )
    ctx["dispatcher"] = dispatcher
    ctx["orchestrator"] = orchestrator
    ctx["db"] = db
    ctx["retrieval"] = retrieval
    ctx["event_bus"] = event_bus


async def arq_shutdown(ctx: dict[str, Any]) -> None:
    await ctx["dispatcher"].close()
    await ctx["event_bus"].close()
    await ctx["retrieval"].close()
    await ctx["db"].dispose()


async def arq_index_project(ctx: dict[str, Any], project_id: str, index_id: str) -> None:
    dispatcher: BackgroundJobDispatcher = ctx["dispatcher"]
    await dispatcher.run_index_project_inline(project_id, index_id)


async def arq_execute_workflow(
    ctx: dict[str, Any],
    run_id: str,
    thread_id: str,
    initial_state: dict[str, Any] | None = None,
    resume_value: Any = None,
) -> dict[str, Any]:
    orchestrator: DevSquadOrchestrator = ctx["orchestrator"]
    return await orchestrator.execute_or_resume(
        run_id=run_id,
        thread_id=thread_id,
        initial_state=initial_state,  # type: ignore[arg-type]
        resume_value=resume_value,
    )


class WorkerSettings:
    """ARQ worker configuration referenced by docker-compose.yml."""

    functions = [arq_index_project, arq_execute_workflow]
    on_startup = arq_startup
    on_shutdown = arq_shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4
    job_timeout = 1800
