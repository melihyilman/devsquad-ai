"""Durable LangGraph checkpointer lifecycle supporting PostgreSQL and SQLite."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any


@asynccontextmanager
async def open_checkpointer(checkpoint_db_url: str) -> AsyncIterator[Any]:
    """Open and initialize either AsyncPostgresSaver or AsyncSqliteSaver based on URL scheme."""
    if checkpoint_db_url.startswith("postgres"):
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        async with AsyncPostgresSaver.from_conn_string(checkpoint_db_url) as saver:
            await saver.setup()
            yield saver
        return

    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    # Normalize sqlite:///path or raw path
    conn_str = checkpoint_db_url
    for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
        if conn_str.startswith(prefix):
            conn_str = conn_str[len(prefix) :]
            break
    if conn_str != ":memory:":
        Path(conn_str).parent.mkdir(parents=True, exist_ok=True)

    async with AsyncSqliteSaver.from_conn_string(conn_str) as saver:
        await saver.setup()
        yield saver
