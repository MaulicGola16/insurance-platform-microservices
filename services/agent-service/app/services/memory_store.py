"""PostgreSQL access for agent memory (ADR-0014). Every query is scoped to one user_id (BR-23)."""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.models.tables import MemoryEpisodeRow, MemoryFactRow, WorkingMemoryRow
from app.services.chatbot.memory import MAX_NOTES


class MemoryStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    # ---------------------------------------------------------------- working memory

    async def working(self, conversation_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, Any] | None:
        async with self.sessions() as s:
            row = await s.get(WorkingMemoryRow, conversation_id)
        return row.slots if row is not None and row.user_id == user_id else None

    async def save_working(
        self, conversation_id: uuid.UUID, user_id: uuid.UUID, slots: dict[str, Any], now: datetime
    ) -> None:
        stmt = insert(WorkingMemoryRow).values(
            conversation_id=conversation_id, user_id=user_id, slots=slots, updated_at=now
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["conversation_id"],
            set_={"slots": stmt.excluded.slots, "updated_at": stmt.excluded.updated_at},
            where=WorkingMemoryRow.user_id == user_id,
        )
        async with self.sessions.begin() as s:
            await s.execute(stmt)

    # ---------------------------------------------------------------- semantic memory

    async def facts(self, user_id: uuid.UUID) -> Sequence[MemoryFactRow]:
        async with self.sessions() as s:
            return (
                await s.scalars(
                    select(MemoryFactRow)
                    .where(MemoryFactRow.user_id == user_id)
                    .order_by(MemoryFactRow.key, MemoryFactRow.updated_at)
                )
            ).all()

    async def remember(
        self,
        user_id: uuid.UUID,
        key: str,
        value: str,
        source: str,
        conversation_id: uuid.UUID | None,
        now: datetime,
    ) -> bool:
        """Store a fact: one value per key (replaced); notes are capped at MAX_NOTES. True if it changed."""
        async with self.sessions.begin() as s:
            existing = (
                await s.scalars(
                    select(MemoryFactRow)
                    .where(MemoryFactRow.user_id == user_id, MemoryFactRow.key == key)
                    .order_by(MemoryFactRow.updated_at)
                )
            ).all()
            if any(r.value.lower() == value.lower() for r in existing):
                return False
            if key != "note":
                for r in existing:
                    await s.delete(r)
            elif len(existing) >= MAX_NOTES:
                for r in existing[: len(existing) - MAX_NOTES + 1]:
                    await s.delete(r)
            s.add(
                MemoryFactRow(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    key=key,
                    value=value,
                    source=source,
                    conversation_id=conversation_id,
                    created_at=now,
                    updated_at=now,
                )
            )
        return True

    async def forget_key(self, user_id: uuid.UUID, key: str) -> int:
        async with self.sessions.begin() as s:
            result = await s.execute(
                delete(MemoryFactRow).where(MemoryFactRow.user_id == user_id, MemoryFactRow.key == key)
            )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    # ---------------------------------------------------------------- episodic memory

    async def episodes(
        self, user_id: uuid.UUID, limit: int, exclude: uuid.UUID | None = None
    ) -> Sequence[MemoryEpisodeRow]:
        q = select(MemoryEpisodeRow).where(MemoryEpisodeRow.user_id == user_id)
        if exclude is not None:
            q = q.where(MemoryEpisodeRow.conversation_id != exclude)
        async with self.sessions() as s:
            return (await s.scalars(q.order_by(MemoryEpisodeRow.updated_at.desc()).limit(limit))).all()

    async def save_episode(
        self,
        conversation_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        summary: str,
        events: list[str],
        now: datetime,
    ) -> None:
        stmt = insert(MemoryEpisodeRow).values(
            conversation_id=conversation_id,
            user_id=user_id,
            role=role,
            summary=summary,
            events=events,
            created_at=now,
            updated_at=now,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["conversation_id"],
            set_={"summary": stmt.excluded.summary, "events": stmt.excluded.events, "updated_at": now},
            where=MemoryEpisodeRow.user_id == user_id,
        )
        async with self.sessions.begin() as s:
            await s.execute(stmt)

    # ---------------------------------------------------------------- forgetting

    async def forget_all(self, user_id: uuid.UUID) -> None:
        async with self.sessions.begin() as s:
            for table in (MemoryFactRow, MemoryEpisodeRow, WorkingMemoryRow):
                await s.execute(delete(table).where(table.user_id == user_id))

    async def delete_expired(self, now: datetime, retention_days: int) -> int:
        cutoff = now - timedelta(days=retention_days)
        removed = 0
        async with self.sessions.begin() as s:
            for table in (MemoryFactRow, MemoryEpisodeRow, WorkingMemoryRow):
                result = await s.execute(delete(table).where(table.updated_at < cutoff))
                removed += int(result.rowcount or 0)  # type: ignore[attr-defined]
        return removed
