"""LangGraph checkpoints in `agent_db` over SQLAlchemy + asyncpg (ADR-0013 §5).

The official PostgreSQL saver needs psycopg (LGPL-3.0, not allowed without approval), so this is a small
async saver with the same storage model as LangGraph's `InMemorySaver`:
checkpoints, one blob per (channel, version), and pending writes per task. Values are serialised with the
saver's serde (LangGraph's JsonPlusSerializer). Async only; the graph is always run with `ainvoke`.

Nothing here knows about users: the caller checks conversation ownership before touching a thread.
"""

import random
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
    writes_sort_key,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

_UPSERT_CHECKPOINT = text(
    """INSERT INTO graph_checkpoint (thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                                     type, checkpoint, metadata_type, metadata, created_at)
       VALUES (:thread_id, :ns, :id, :parent, :type, :checkpoint, :mtype, :metadata, now())
       ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id)
       DO UPDATE SET type = EXCLUDED.type, checkpoint = EXCLUDED.checkpoint,
                     metadata_type = EXCLUDED.metadata_type, metadata = EXCLUDED.metadata"""
)
_UPSERT_BLOB = text(
    """INSERT INTO graph_checkpoint_blob (thread_id, checkpoint_ns, channel, version, type, blob)
       VALUES (:thread_id, :ns, :channel, :version, :type, :blob)
       ON CONFLICT (thread_id, checkpoint_ns, channel, version) DO NOTHING"""
)
_WRITE_KEEP = text(
    """INSERT INTO graph_checkpoint_write
       (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, task_path, channel, type, value)
       VALUES (:thread_id, :ns, :id, :task_id, :idx, :task_path, :channel, :type, :value)
       ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO NOTHING"""
)
_WRITE_REPLACE = text(
    """INSERT INTO graph_checkpoint_write
       (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, task_path, channel, type, value)
       VALUES (:thread_id, :ns, :id, :task_id, :idx, :task_path, :channel, :type, :value)
       ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO UPDATE SET
       task_path = EXCLUDED.task_path, channel = EXCLUDED.channel,
       type = EXCLUDED.type, value = EXCLUDED.value"""
)


def _thread_config(thread_id: str, ns: str, checkpoint_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": thread_id, "checkpoint_ns": ns, "checkpoint_id": checkpoint_id}}


# children first; fixed statements (no table names built at runtime)
DELETE_THREAD = (
    text("DELETE FROM graph_checkpoint_write WHERE thread_id = :t"),
    text("DELETE FROM graph_checkpoint_blob WHERE thread_id = :t"),
    text("DELETE FROM graph_checkpoint WHERE thread_id = :t"),
)
DELETE_THREADS = (
    text("DELETE FROM graph_checkpoint_write WHERE thread_id = ANY(:threads)"),
    text("DELETE FROM graph_checkpoint_blob WHERE thread_id = ANY(:threads)"),
    text("DELETE FROM graph_checkpoint WHERE thread_id = ANY(:threads)"),
)


class SqlAlchemyCheckpointSaver(BaseCheckpointSaver[str]):
    def __init__(self, engine: AsyncEngine, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.engine = engine

    # ------------------------------------------------------------------------------------------ reads

    async def _tuple(self, conn: Any, row: Any) -> CheckpointTuple:
        thread_id, ns, checkpoint_id = row.thread_id, row.checkpoint_ns, row.checkpoint_id
        checkpoint: Checkpoint = self.serde.loads_typed((row.type, bytes(row.checkpoint)))
        values: dict[str, Any] = {}
        versions = checkpoint["channel_versions"]
        if versions:
            blobs = await conn.execute(
                text(
                    "SELECT channel, version, type, blob FROM graph_checkpoint_blob "
                    "WHERE thread_id = :t AND checkpoint_ns = :ns AND channel = ANY(:channels)"
                ),
                {"t": thread_id, "ns": ns, "channels": list(versions)},
            )
            for b in blobs:
                if str(versions.get(b.channel)) == b.version and b.type != "empty":
                    values[b.channel] = self.serde.loads_typed((b.type, bytes(b.blob)))
        writes = (
            await conn.execute(
                text(
                    "SELECT task_id, idx, task_path, channel, type, value FROM graph_checkpoint_write "
                    "WHERE thread_id = :t AND checkpoint_ns = :ns AND checkpoint_id = :id"
                ),
                {"t": thread_id, "ns": ns, "id": checkpoint_id},
            )
        ).all()
        writes.sort(key=lambda w: writes_sort_key(w.task_path, w.task_id, w.idx))
        return CheckpointTuple(
            config=_thread_config(thread_id, ns, checkpoint_id),
            checkpoint={**checkpoint, "channel_values": values},
            metadata=self.serde.loads_typed((row.metadata_type, bytes(row.metadata))),
            parent_config=_thread_config(thread_id, ns, row.parent_checkpoint_id)
            if row.parent_checkpoint_id
            else None,
            pending_writes=[
                (w.task_id, w.channel, self.serde.loads_typed((w.type, bytes(w.value)))) for w in writes
            ],
        )

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        cfg = config["configurable"]
        params: dict[str, Any] = {"t": cfg["thread_id"], "ns": cfg.get("checkpoint_ns", "")}
        sql = "SELECT * FROM graph_checkpoint WHERE thread_id = :t AND checkpoint_ns = :ns"
        if checkpoint_id := get_checkpoint_id(config):
            sql += " AND checkpoint_id = :id"
            params["id"] = checkpoint_id
        else:
            sql += " ORDER BY checkpoint_id DESC LIMIT 1"
        async with self.engine.connect() as conn:
            row = (await conn.execute(text(sql), params)).first()
            return await self._tuple(conn, row) if row else None

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        sql = "SELECT * FROM graph_checkpoint WHERE true"
        params: dict[str, Any] = {}
        if config:
            cfg = config["configurable"]
            sql += " AND thread_id = :t"
            params["t"] = cfg["thread_id"]
            if cfg.get("checkpoint_ns") is not None:
                sql += " AND checkpoint_ns = :ns"
                params["ns"] = cfg["checkpoint_ns"]
            if checkpoint_id := get_checkpoint_id(config):
                sql += " AND checkpoint_id = :id"
                params["id"] = checkpoint_id
        if before and (before_id := get_checkpoint_id(before)):
            sql += " AND checkpoint_id < :before"
            params["before"] = before_id
        sql += " ORDER BY checkpoint_id DESC"
        remaining = limit
        async with self.engine.connect() as conn:
            rows = (await conn.execute(text(sql), params)).all()
            for row in rows:
                if remaining is not None and remaining <= 0:
                    break
                if filter:
                    meta = self.serde.loads_typed((row.metadata_type, bytes(row.metadata)))
                    if not all(meta.get(k) == v for k, v in filter.items()):
                        continue
                if remaining is not None:
                    remaining -= 1
                yield await self._tuple(conn, row)

    # ----------------------------------------------------------------------------------------- writes

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        cfg = config["configurable"]
        thread_id, ns = cfg["thread_id"], cfg.get("checkpoint_ns", "")
        c: dict[str, Any] = dict(checkpoint)
        values: dict[str, Any] = c.pop("channel_values")
        ctype, cbytes = self.serde.dumps_typed(c)
        mtype, mbytes = self.serde.dumps_typed(get_checkpoint_metadata(config, metadata))
        async with self.engine.begin() as conn:
            for channel, version in new_versions.items():
                btype, blob = self.serde.dumps_typed(values[channel]) if channel in values else ("empty", b"")
                await conn.execute(
                    _UPSERT_BLOB,
                    {
                        "thread_id": thread_id,
                        "ns": ns,
                        "channel": channel,
                        "version": str(version),
                        "type": btype,
                        "blob": blob,
                    },
                )
            await conn.execute(
                _UPSERT_CHECKPOINT,
                {
                    "thread_id": thread_id,
                    "ns": ns,
                    "id": checkpoint["id"],
                    "parent": cfg.get("checkpoint_id"),
                    "type": ctype,
                    "checkpoint": cbytes,
                    "mtype": mtype,
                    "metadata": mbytes,
                },
            )
        return _thread_config(thread_id, ns, checkpoint["id"])

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        cfg = config["configurable"]
        async with self.engine.begin() as conn:
            for i, (channel, value) in enumerate(writes):
                idx = WRITES_IDX_MAP.get(channel, i)
                vtype, vbytes = self.serde.dumps_typed(value)
                # regular writes are kept on retry; special writes (errors, interrupts) are replaced
                await conn.execute(
                    _WRITE_KEEP if idx >= 0 else _WRITE_REPLACE,
                    {
                        "thread_id": cfg["thread_id"],
                        "ns": cfg.get("checkpoint_ns", ""),
                        "id": cfg["checkpoint_id"],
                        "task_id": task_id,
                        "idx": idx,
                        "task_path": task_path,
                        "channel": channel,
                        "type": vtype,
                        "value": vbytes,
                    },
                )

    async def adelete_thread(self, thread_id: str) -> None:
        async with self.engine.begin() as conn:
            for sql in DELETE_THREAD:
                await conn.execute(sql, {"t": thread_id})

    async def delete_expired(self, now: datetime, ttl_days: int) -> int:
        """Drop every thread whose newest checkpoint is older than the TTL (BR-15). Returns the count."""
        cutoff = now - timedelta(days=ttl_days)
        async with self.engine.begin() as conn:
            threads = (
                (
                    await conn.execute(
                        text(
                            "SELECT thread_id FROM graph_checkpoint "
                            "GROUP BY thread_id HAVING max(created_at) < :cutoff"
                        ),
                        {"cutoff": cutoff},
                    )
                )
                .scalars()
                .all()
            )
            for sql in DELETE_THREADS:
                await conn.execute(
                    sql,
                    {"threads": list(threads)},
                )
        return len(threads)

    def get_next_version(self, current: str | None, channel: None) -> str:
        """Same scheme as InMemorySaver: zero-padded counter plus a random suffix, compared as strings."""
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(current.split(".")[0])
        return f"{current_v + 1:032}.{random.random():016}"  # noqa: S311 - not security sensitive
