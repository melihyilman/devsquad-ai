"""Dual-mode (Redis + in-memory fallback) pub/sub event bus and cooperative cancellation store."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from app.config import Settings


class RunEventBus:
    """Publishes live run events for SSE tailing and tracks cooperative cancellation flags."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._use_memory = settings.use_in_memory_queue
        self._redis: Any = None
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)
        self._cancelled_runs: set[str] = set()

    async def _get_redis(self) -> Any | None:
        if self._use_memory:
            return None
        if self._redis is not None:
            return self._redis
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(self.settings.redis_url, decode_responses=True)
            await client.ping()
            self._redis = client
            return client
        except Exception:
            self._use_memory = True
            return None

    async def publish_event(self, run_id: str, event_dict: dict[str, Any]) -> None:
        # Always fan out to local process subscribers immediately
        for q in list(self._subscribers.get(run_id, set())):
            q.put_nowait(event_dict)

        r_client = await self._get_redis()
        if r_client is not None:
            await r_client.publish(f"devsquad:run:{run_id}:events", json.dumps(event_dict))

    @asynccontextmanager
    async def subscribe(self, run_id: str) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers[run_id].add(queue)
        r_client = await self._get_redis()
        reader_task: asyncio.Task[None] | None = None
        pubsub: Any = None

        if r_client is not None:
            pubsub = r_client.pubsub()
            await pubsub.subscribe(f"devsquad:run:{run_id}:events")

            async def _pump_redis() -> None:
                try:
                    async for msg in pubsub.listen():
                        if msg.get("type") == "message":
                            data = json.loads(msg["data"])
                            queue.put_nowait(data)
                except asyncio.CancelledError:
                    pass

            reader_task = asyncio.create_task(_pump_redis())

        try:
            yield queue
        finally:
            self._subscribers[run_id].discard(queue)
            if reader_task is not None:
                reader_task.cancel()
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(f"devsquad:run:{run_id}:events")
                    await pubsub.close()
                except Exception:
                    pass

    async def request_cancel(self, run_id: str) -> None:
        self._cancelled_runs.add(run_id)
        r_client = await self._get_redis()
        if r_client is not None:
            await r_client.setex(f"devsquad:run:{run_id}:cancel", 7200, "1")

    async def is_cancelled(self, run_id: str) -> bool:
        if run_id in self._cancelled_runs:
            return True
        r_client = await self._get_redis()
        if r_client is not None:
            val = await r_client.get(f"devsquad:run:{run_id}:cancel")
            return val == "1"
        return False

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None
