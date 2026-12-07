"""RabbitMQ wiring with aio-pika (T-13, T-16): topology, consumers, retry republish, delivery tasks."""

import asyncio
import uuid
from datetime import timedelta

import aio_pika
import structlog
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractQueue

from app.events.consumer import process
from app.services.notifier import Notifier
from app.services.templates import EVENT_TEMPLATES

log = structlog.get_logger()
EXCHANGE = "insurance.events"
DLX = "insurance.events.dlx"


def queue_name(routing_key: str) -> str:
    return f"notification.{routing_key}"


async def declare_topology(channel: AbstractChannel) -> dict[str, AbstractQueue]:
    """Idempotent: topic exchange, DLX, one durable queue + DLQ per consumed routing key (ADR-0003)."""
    events = await channel.declare_exchange(EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
    dlx = await channel.declare_exchange(DLX, aio_pika.ExchangeType.TOPIC, durable=True)
    queues: dict[str, AbstractQueue] = {}
    for rk in EVENT_TEMPLATES:
        name = queue_name(rk)
        dlq = await channel.declare_queue(f"{name}.dlq", durable=True)
        await dlq.bind(dlx, routing_key=f"{name}.dlq")
        q = await channel.declare_queue(
            name,
            durable=True,
            arguments={"x-dead-letter-exchange": DLX, "x-dead-letter-routing-key": f"{name}.dlq"},
        )
        await q.bind(events, routing_key=rk)
        queues[rk] = q
    return queues


class Worker:
    def __init__(self, notifier: Notifier, rabbitmq_url: str, max_retries: int = 3) -> None:
        self.notifier = notifier
        self.url = rabbitmq_url
        self.max_retries = max_retries
        self.tasks: set[asyncio.Task[str]] = set()

    def _deliver_later(self, ids: list[uuid.UUID]) -> None:
        for nid in ids:  # delivery never blocks the ack (BR-10)
            t = asyncio.create_task(self.notifier.deliver(nid))
            self.tasks.add(t)
            t.add_done_callback(self.tasks.discard)

    async def on_message(
        self, channel: AbstractChannel, routing_key: str, message: AbstractIncomingMessage
    ) -> None:
        retries = int((message.headers or {}).get("x-retry-count", 0) or 0)
        result = await process(self.notifier, routing_key, message.body, retries, self.max_retries)
        if result.outcome == "ack":
            await message.ack()
            self._deliver_later(result.created)
        elif result.outcome == "dead":
            await message.reject(requeue=False)
        else:
            await asyncio.sleep(min(2**retries, 30))
            await channel.default_exchange.publish(
                aio_pika.Message(
                    body=message.body,
                    content_type=message.content_type,
                    message_id=message.message_id,
                    headers={**(message.headers or {}), "x-retry-count": retries + 1},
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=queue_name(routing_key),
            )
            await message.ack()

    async def sweep(self) -> None:
        """Deliver QUEUED notifications older than 2 min (e.g. after a restart or ADMIN retry)."""
        while True:
            await asyncio.sleep(60)
            try:
                cutoff = self.notifier.clock() - timedelta(minutes=2)
                self._deliver_later(await self.notifier.pending_ids(cutoff))
            except Exception as e:
                log.warning("sweep_failed", error=type(e).__name__)

    async def run(self) -> None:
        await self.notifier.ensure_default_templates()
        connection = await aio_pika.connect_robust(self.url)
        async with connection:
            channel = await connection.channel()
            await channel.set_qos(prefetch_count=10)
            queues = await declare_topology(channel)
            for rk, q in queues.items():

                async def cb(msg: AbstractIncomingMessage, rk: str = rk) -> None:
                    await self.on_message(channel, rk, msg)

                await q.consume(cb)
            log.info("worker_started", queues=len(queues))
            await self.sweep()
