"""Event plumbing (ADR-0003): outbox writer, relay, and a broker abstraction.

Business code only ever calls `add_event()` inside its DB transaction (BR-15). The relay publishes
outbox rows through an `EventPublisher`; the RabbitMQ implementation lives in `rabbit.py`, tests use
`RecordingPublisher`.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import correlation_id_var
from app.models.policy import OutboxEventRow

log = structlog.get_logger()
EXCHANGE = "insurance.events"
DLX = "insurance.events.dlx"


class EventPublisher(Protocol):
    async def publish(self, routing_key: str, envelope: dict[str, Any], message_id: str) -> None: ...


@dataclass
class RecordingPublisher:
    """In-memory publisher for tests."""

    messages: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    fail: bool = False

    async def publish(self, routing_key: str, envelope: dict[str, Any], message_id: str) -> None:
        if self.fail:
            raise ConnectionError("broker down")
        self.messages.append((routing_key, envelope))

    def of_type(self, event_type: str) -> list[dict[str, Any]]:
        return [env for _, env in self.messages if env["eventType"] == event_type]


def add_event(
    session: AsyncSession,
    now: datetime,
    event_type: str,
    routing_key: str,
    aggregate_id: uuid.UUID,
    data: dict[str, Any],
) -> None:
    """Writes one outbox row in the caller's transaction, wrapped in the platform envelope."""
    event_id = uuid.uuid4()
    cid = correlation_id_var.get() or None
    envelope = {
        "eventId": str(event_id),
        "eventType": event_type,
        "eventVersion": 1,
        "occurredAt": now.isoformat(),
        "producer": "policy-service",
        "correlationId": cid,
        "data": data,
    }
    session.add(
        OutboxEventRow(
            id=event_id,
            aggregate_id=aggregate_id,
            event_type=event_type,
            routing_key=routing_key,
            payload=envelope,
            correlation_id=cid,
            created_at=now,
            published_at=None,
        )
    )


async def relay_once(
    sessions: async_sessionmaker[AsyncSession], publisher: EventPublisher, clock: Callable[[], datetime]
) -> int:
    """Publishes up to 100 pending rows. A row is marked published only after a successful send;
    a failure aborts the batch (rolled back) so it is retried next tick — at-least-once delivery."""
    async with sessions.begin() as s:
        rows = (
            await s.scalars(
                select(OutboxEventRow)
                .where(OutboxEventRow.published_at.is_(None))
                .order_by(OutboxEventRow.created_at)
                .limit(100)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for row in rows:
            await publisher.publish(row.routing_key, row.payload, str(row.id))
            row.published_at = clock()
    if rows:
        log.info("outbox_published", count=len(rows))
    return len(rows)
