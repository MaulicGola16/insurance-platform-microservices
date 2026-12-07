"""Message outcome policy, independent of aio-pika so it is unit-testable.

ack      → handled (or duplicate)
dead     → permanent failure (malformed event, unknown user) → DLQ via reject(requeue=False)
retry    → transient failure (auth-service down …) → republish with x-retry-count+1, DLQ after max retries
"""

import uuid
from dataclasses import dataclass, field
from typing import Literal

import structlog

from app.services.notifier import InvalidEvent, Notifier
from app.services.recipients import RecipientNotFound

log = structlog.get_logger()
Outcome = Literal["ack", "dead", "retry"]


@dataclass
class Result:
    outcome: Outcome
    created: list[uuid.UUID] = field(default_factory=list)


async def process(
    notifier: Notifier, routing_key: str, body: bytes, retry_count: int, max_retries: int
) -> Result:
    try:
        return Result("ack", await notifier.handle(routing_key, body))
    except (InvalidEvent, RecipientNotFound) as e:
        log.error("INVALID_EVENT", routingKey=routing_key, reason=type(e).__name__, detail=str(e)[:200])
        return Result("dead")
    except Exception as e:  # transient: auth-service / DB hiccup
        if retry_count >= max_retries:
            log.error("event_retries_exhausted", routingKey=routing_key, error=type(e).__name__)
            return Result("dead")
        log.warning("event_retry", routingKey=routing_key, attempt=retry_count + 1, error=type(e).__name__)
        return Result("retry")
