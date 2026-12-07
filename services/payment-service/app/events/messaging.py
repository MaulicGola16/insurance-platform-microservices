"""Transactional outbox, relay and RabbitMQ adapters (ADR-0003).

Business code only calls `add_event()` inside its DB transaction. The relay publishes pending rows
(at-least-once) and the consumer hands decoded envelopes to a handler. Both sides sit behind small
protocols so tests can call handlers directly and capture published messages without a broker.
"""

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import correlation_id_var
from app.models.tables import OutboxRow

log = structlog.get_logger()

EXCHANGE = "insurance.events"
DLX = "insurance.events.dlx"
POLICY_CANCELLED_QUEUE = "payment.policy.cancelled"


def add_event(
    session: AsyncSession,
    event_type: str,
    routing_key: str,
    aggregate_id: uuid.UUID,
    data: dict[str, Any],
    now: datetime,
) -> None:
    """Write an event envelope into the outbox, in the caller's transaction (BR-7)."""
    event_id = uuid.uuid4()
    cid = correlation_id_var.get() or None
    envelope = {
        "eventId": str(event_id),
        "eventType": event_type,
        "eventVersion": 1,
        "occurredAt": now.isoformat(),
        "producer": "payment-service",
        "correlationId": cid,
        "data": data,
    }
    session.add(
        OutboxRow(
            id=event_id,
            aggregate_id=aggregate_id,
            event_type=event_type,
            routing_key=routing_key,
            payload=envelope,
            correlation_id=cid,
            created_at=now,
        )
    )


class Publisher(Protocol):
    async def publish(
        self, routing_key: str, body: bytes, message_id: str, correlation_id: str | None
    ) -> None: ...


async def relay_once(sessions: async_sessionmaker[AsyncSession], publisher: Publisher, now: datetime) -> int:
    """Publish up to 100 pending outbox rows; a row is marked only after a successful publish."""
    async with sessions.begin() as s:
        rows = (
            await s.scalars(
                select(OutboxRow)
                .where(OutboxRow.published_at.is_(None))
                .order_by(OutboxRow.created_at)
                .limit(100)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for row in rows:
            await publisher.publish(
                row.routing_key, json.dumps(row.payload).encode(), str(row.id), row.correlation_id
            )
            row.published_at = now
        return len(rows)


class AioPikaPublisher:
    """Publishes persistent JSON messages to the `insurance.events` topic exchange."""

    def __init__(self, exchange: Any) -> None:
        self.exchange = exchange

    async def publish(
        self, routing_key: str, body: bytes, message_id: str, correlation_id: str | None
    ) -> None:
        import aio_pika

        message = aio_pika.Message(
            body,
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=message_id,
            headers={"correlationId": correlation_id} if correlation_id else {},
        )
        await self.exchange.publish(message, routing_key=routing_key)


Handler = Callable[[dict[str, Any]], Awaitable[None]]


async def handle_with_retries(handler: Handler, envelope: dict[str, Any], attempts: int = 3) -> None:
    """Up to `attempts` tries with backoff (1 s, 5 s); the last failure propagates → message dead-lettered."""
    delays = [1.0, 5.0]
    for attempt in range(1, attempts + 1):
        try:
            await handler(envelope)
            return
        except Exception:
            if attempt == attempts:
                raise
            await asyncio.sleep(delays[min(attempt - 1, len(delays) - 1)])


class RabbitRuntime:
    """Owns the broker connection: declares topology, runs the consumer and the outbox relay loop."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.connection: Any = None
        self.publisher: AioPikaPublisher | None = None

    async def start(self, on_policy_cancelled: Handler) -> None:
        import aio_pika

        self.connection = await aio_pika.connect_robust(self.url)
        channel = await self.connection.channel()
        await channel.set_qos(prefetch_count=10)
        events = await channel.declare_exchange(EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
        dlx = await channel.declare_exchange(DLX, aio_pika.ExchangeType.TOPIC, durable=True)
        queue = await channel.declare_queue(
            POLICY_CANCELLED_QUEUE,
            durable=True,
            arguments={
                "x-dead-letter-exchange": DLX,
                "x-dead-letter-routing-key": f"{POLICY_CANCELLED_QUEUE}.dlq",
            },
        )
        await queue.bind(events, routing_key="policy.cancelled")
        dlq = await channel.declare_queue(f"{POLICY_CANCELLED_QUEUE}.dlq", durable=True)
        await dlq.bind(dlx, routing_key=f"{POLICY_CANCELLED_QUEUE}.dlq")

        async def on_message(message: Any) -> None:
            async with message.process(requeue=False):  # exception → reject → DLQ
                envelope = json.loads(message.body)
                token = correlation_id_var.set(envelope.get("correlationId") or "")
                try:
                    await handle_with_retries(on_policy_cancelled, envelope)
                finally:
                    correlation_id_var.reset(token)

        await queue.consume(on_message)
        self.publisher = AioPikaPublisher(events)

    @property
    def healthy(self) -> bool:
        return self.connection is not None and not self.connection.is_closed

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
