"""PostgreSQL access for conversations, messages, tasks and the audit log. No business rules here."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.models.tables import (
    AgentAuditRow,
    AgentTaskRow,
    ConversationRow,
    MemoryEpisodeRow,
    MessageRow,
    WorkingMemoryRow,
)


class Store:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def get_conversation(self, conversation_id: uuid.UUID) -> ConversationRow | None:
        async with self.sessions() as s:
            return await s.get(ConversationRow, conversation_id)

    async def history(self, conversation_id: uuid.UUID, turns: int) -> list[MessageRow]:
        if turns <= 0:
            return []
        async with self.sessions() as s:
            rows = (
                await s.scalars(
                    select(MessageRow)
                    .where(MessageRow.conversation_id == conversation_id)
                    .order_by(MessageRow.created_at.desc(), MessageRow.role.asc())
                    .limit(turns * 2)
                )
            ).all()
        return list(reversed(rows))

    async def messages(self, conversation_id: uuid.UUID) -> Sequence[MessageRow]:
        async with self.sessions() as s:
            return (
                await s.scalars(
                    select(MessageRow)
                    .where(MessageRow.conversation_id == conversation_id)
                    .order_by(MessageRow.created_at.asc(), MessageRow.role.desc())
                )
            ).all()

    async def list_conversations(self, user_id: uuid.UUID) -> Sequence[ConversationRow]:
        async with self.sessions() as s:
            return (
                await s.scalars(
                    select(ConversationRow)
                    .where(ConversationRow.user_id == user_id)
                    .order_by(ConversationRow.updated_at.desc())
                    .limit(50)
                )
            ).all()

    async def save_turn(
        self,
        *,
        conversation: ConversationRow | None,
        new_conversation: dict[str, Any] | None,
        user_message: dict[str, Any],
        assistant_message: dict[str, Any],
        audit: dict[str, Any],
        now: datetime,
    ) -> None:
        """One transaction: create/touch the conversation, append both messages, write the audit row."""
        async with self.sessions.begin() as s:
            if new_conversation is not None:
                s.add(ConversationRow(**new_conversation, created_at=now, updated_at=now))
                await s.flush()
                conv_id = new_conversation["id"]
            else:
                assert conversation is not None  # noqa: S101 - caller guarantees one of the two
                conv_id = conversation.id
                await s.execute(
                    update(ConversationRow).where(ConversationRow.id == conv_id).values(updated_at=now)
                )
            s.add(MessageRow(id=uuid.uuid4(), conversation_id=conv_id, created_at=now, **user_message))
            s.add(MessageRow(id=uuid.uuid4(), conversation_id=conv_id, created_at=now, **assistant_message))
            s.add(AgentAuditRow(id=uuid.uuid4(), conversation_id=conv_id, created_at=now, **audit))

    async def delete_conversation(self, conversation_id: uuid.UUID) -> None:
        """BR-26: messages (cascade), working memory, episode go; tasks are kept but unlinked; audit stays."""
        async with self.sessions.begin() as s:
            await s.execute(
                update(AgentTaskRow)
                .where(AgentTaskRow.conversation_id == conversation_id)
                .values(conversation_id=None)
            )
            await s.execute(
                delete(WorkingMemoryRow).where(WorkingMemoryRow.conversation_id == conversation_id)
            )
            await s.execute(
                delete(MemoryEpisodeRow).where(MemoryEpisodeRow.conversation_id == conversation_id)
            )
            await s.execute(delete(ConversationRow).where(ConversationRow.id == conversation_id))

    async def create_task(self, **values: Any) -> AgentTaskRow:
        row = AgentTaskRow(id=uuid.uuid4(), status="OPEN", **values)
        async with self.sessions.begin() as s:
            s.add(row)
        return row

    async def list_tasks(
        self,
        *,
        customer_id: uuid.UUID | None = None,
        agent_id: uuid.UUID | None = None,
        status: str | None = None,
    ) -> Sequence[AgentTaskRow]:
        q = select(AgentTaskRow).order_by(AgentTaskRow.created_at.desc()).limit(200)
        if customer_id is not None:
            q = q.where(AgentTaskRow.customer_id == customer_id)
        if agent_id is not None:
            q = q.where(AgentTaskRow.assigned_agent_id == agent_id)
        if status is not None:
            q = q.where(AgentTaskRow.status == status)
        async with self.sessions() as s:
            return (await s.scalars(q)).all()

    async def get_task(self, task_id: uuid.UUID) -> AgentTaskRow | None:
        async with self.sessions() as s:
            return await s.get(AgentTaskRow, task_id)

    async def resolve_task(
        self, task_id: uuid.UUID, status: str, resolved_by: uuid.UUID, note: str, now: datetime
    ) -> AgentTaskRow | None:
        """Conditional update: only an OPEN task changes (two reviewers racing → one wins)."""
        async with self.sessions.begin() as s:
            return (
                await s.scalars(
                    update(AgentTaskRow)
                    .where(AgentTaskRow.id == task_id, AgentTaskRow.status == "OPEN")
                    .values(status=status, resolved_by=resolved_by, resolution_note=note, resolved_at=now)
                    .returning(AgentTaskRow)
                )
            ).one_or_none()
