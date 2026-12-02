"""RabbitMQ adapter (aio-pika): publisher for the outbox relay and consumers for payment events.

Queues (ADR-0003): `policy.<routing key>` bound to `insurance.events`, dead-lettered to
`insurance.events.dlx` → `<queue>.dlq`. A failed message is retried up to 3 times (re-published with an
`x-attempt` header after a short delay), then rejected without requeue → DLQ.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import aio_pika
import structlog
from aio_pika.abc import AbstractIncomingMessage, AbstractRobustConnection

from app.events.bus import DLX, EXCHANGE

log = structlog.get_logger()
QUEUES = {
    "policy.payment.succeeded": "payment.succeeded",
    "policy.payment.failed": "payment.failed",
    "policy.payment.refund_processed": "payment.refund_processed",
}
MAX_ATTEMPTS = 3

Handler = Callable[[str, dict[str, Any]], Awaitable[None]]


class RabbitBus:
    def __init__(self, url: str) -> None:
        self.url = url
        self.connection: AbstractRobustConnection | None = None
        self.exchange: aio_pika.abc.AbstractExchange | None = None

    async def connect(self) -> None:
        self.connection = await aio_pika.connect_robust(self.url)
        channel = await self.connection.channel(publisher_confirms=True)
        await channel.set_qos(prefetch_count=10)
        self.exchange = await channel.declare_exchange(EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
        self._channel = channel

    async def publish(self, routing_key: str, envelope: dict[str, Any], message_id: str) -> None:
        if self.exchange is None:
            raise RuntimeError("RabbitBus.connect() must be called first")
        await self.exchange.publish(
            aio_pika.Message(
                json.dumps(envelope).encode(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=message_id,
                type=str(envelope.get("eventType")),
                headers={"correlationId": envelope.get("correlationId") or ""},
            ),
            routing_key=routing_key,
        )

    async def consume(self, handler: Handler) -> None:
        dlx = await self._channel.declare_exchange(DLX, aio_pika.ExchangeType.TOPIC, durable=True)
        for queue_name, routing_key in QUEUES.items():
            dlq = await self._channel.declare_queue(f"{queue_name}.dlq", durable=True)
            await dlq.bind(dlx, routing_key=f"{queue_name}.dlq")
            queue = await self._channel.declare_queue(
                queue_name,
                durable=True,
                arguments={"x-dead-letter-exchange": DLX, "x-dead-letter-routing-key": f"{queue_name}.dlq"},
            )
            await queue.bind(EXCHANGE, routing_key=routing_key)
            await queue.consume(self._wrap(queue_name, routing_key, handler))

    def _wrap(
        self, queue_name: str, routing_key: str, handler: Handler
    ) -> Callable[[AbstractIncomingMessage], Awaitable[None]]:
        async def on_message(message: AbstractIncomingMessage) -> None:
            attempt = int((message.headers or {}).get("x-attempt", 1))  # type: ignore[arg-type]
            try:
                await handler(routing_key, json.loads(message.body))
                await message.ack()
            except Exception as e:
                log.warning(
                    "event_handling_failed", queue=queue_name, attempt=attempt, error=type(e).__name__
                )
                if attempt < MAX_ATTEMPTS:
                    await asyncio.sleep(attempt)  # simple backoff: 1 s, 2 s
                    await self._channel.default_exchange.publish(
                        aio_pika.Message(
                            message.body,
                            content_type="application/json",
                            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                            message_id=message.message_id,
                            headers={**(message.headers or {}), "x-attempt": attempt + 1},
                        ),
                        routing_key=queue_name,
                    )
                    await message.ack()
                else:
                    await message.reject(requeue=False)  # → DLQ

        return on_message

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
