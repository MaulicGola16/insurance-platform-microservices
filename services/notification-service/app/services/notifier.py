"""Event handling (BR-1..BR-4, BR-10): dedupe, render, persist, deliver with retries. Broker-agnostic."""

import asyncio
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import structlog
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.channels.senders import Sender
from app.models.notification import NotificationRow, ProcessedEventRow, TemplateRow
from app.services import rendering
from app.services.recipients import RecipientClient
from app.services.templates import DEFAULTS, EVENT_TEMPLATES

log = structlog.get_logger()


class InvalidEvent(Exception):
    """Permanent: malformed envelope/data → dead-letter, never retried."""


class Envelope(BaseModel):
    model_config = ConfigDict(extra="allow")
    eventId: uuid.UUID
    eventType: str
    eventVersion: int = 1
    occurredAt: datetime | None = None
    producer: str | None = None
    correlationId: str | None = None
    data: dict[str, Any]


def utcnow() -> datetime:
    return datetime.now(UTC)


class Notifier:
    def __init__(
        self,
        engine: AsyncEngine,
        recipients: RecipientClient,
        email: Sender,
        sms: Sender,
        max_attempts: int = 3,
        backoff: Sequence[float] = (2.0, 8.0, 32.0),
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.recipients = recipients
        self.senders: dict[str, Sender] = {"EMAIL": email, "SMS": sms}
        self.max_attempts = max_attempts
        self.backoff = list(backoff)
        self.clock = clock

    # ---------------------------------------------------------------- templates
    async def ensure_default_templates(self) -> int:
        """Idempotent seed of every code x channel (existing rows — including admin edits — are kept)."""
        rows = []
        for code, (subject, html, sms) in DEFAULTS.items():
            rows.append({"code": code, "channel": "EMAIL", "subject": subject, "body_template": html})
            rows.append({"code": code, "channel": "SMS", "subject": None, "body_template": sms})
        now = self.clock()
        stmt = (
            pg_insert(TemplateRow).values([{**r, "updated_at": now} for r in rows]).on_conflict_do_nothing()
        )
        async with self.sessions.begin() as s:
            result = await s.execute(stmt)
            return int(result.rowcount)  # type: ignore[attr-defined]

    # ---------------------------------------------------------------- consume
    def parse(self, routing_key: str, body: bytes) -> Envelope:
        if routing_key not in EVENT_TEMPLATES:
            raise InvalidEvent(f"unexpected routing key {routing_key}")
        try:
            env = Envelope.model_validate_json(body)
            uuid.UUID(str(env.data["customerId"]))
        except (ValidationError, KeyError, ValueError) as e:
            raise InvalidEvent(type(e).__name__) from e
        return env

    async def already_processed(self, event_id: uuid.UUID) -> bool:
        async with self.sessions() as s:
            return await s.get(ProcessedEventRow, event_id) is not None

    async def handle(self, routing_key: str, body: bytes) -> list[uuid.UUID]:
        """Create notifications for one event. Raises InvalidEvent (DLQ) or RecipientUnavailable (retry).

        Returns ids of the new notifications (empty for duplicates); delivery is done by `deliver`.
        """
        env = self.parse(routing_key, body)
        if await self.already_processed(env.eventId):
            log.info("duplicate_event_ignored", eventId=str(env.eventId))
            return []
        customer_id = str(env.data["customerId"])
        recipient = await self.recipients.get(customer_id)  # lookup before writing anything (BR-3)
        code = EVENT_TEMPLATES[routing_key]
        context = {**env.data, "customerName": recipient.full_name}

        now = self.clock()
        ids: list[uuid.UUID] = []
        async with self.sessions.begin() as s:
            marked = await s.execute(
                pg_insert(ProcessedEventRow)
                .values(event_id=env.eventId, event_type=env.eventType, processed_at=now)
                .on_conflict_do_nothing()
            )
            if marked.rowcount == 0:  # type: ignore[attr-defined]  # lost a race with a concurrent duplicate
                return []
            channels = [("EMAIL", recipient.email)] + ([("SMS", recipient.phone)] if recipient.phone else [])
            for channel, to in channels:
                tpl = await s.get(TemplateRow, (code, channel))
                if tpl is None:
                    raise InvalidEvent(f"no template {code}/{channel}")
                try:
                    subject = rendering.render(tpl.subject, context, html=False) if tpl.subject else None
                    body_text = rendering.render(tpl.body_template, context, html=channel == "EMAIL")
                except Exception as e:  # missing fields etc. → event doesn't match its schema
                    raise InvalidEvent(f"render {code}/{channel}: {type(e).__name__}") from e
                nid = uuid.uuid4()
                await s.execute(
                    insert(NotificationRow).values(
                        id=nid,
                        user_id=uuid.UUID(customer_id),
                        channel=channel,
                        template=code,
                        to=to,
                        subject=subject,
                        body=body_text,
                        status="QUEUED",
                        attempts=0,
                        source_event_id=env.eventId,
                        created_at=now,
                    )
                )
                ids.append(nid)
        log.info(
            "notifications_created",
            eventId=str(env.eventId),
            template=code,
            userId=customer_id,
            count=len(ids),
        )
        return ids

    # ---------------------------------------------------------------- deliver (BR-4)
    async def deliver(self, notification_id: uuid.UUID) -> str:
        """Try up to max_attempts with backoff; final status SENT or FAILED. Never raises (BR-10)."""
        async with self.sessions() as s:
            n = await s.get(NotificationRow, notification_id)
            if n is None or n.status != "QUEUED":
                return n.status if n else "MISSING"
            to, subject, body, channel = n.to, n.subject, n.body, n.channel
        sender = self.senders[channel]
        attempt, last_error = 0, None
        while attempt < self.max_attempts:
            attempt += 1
            try:
                await sender.send(to, subject, body)
                await self._finish(notification_id, "SENT", attempt, None)
                log.info("notification_sent", notificationId=str(notification_id), channel=channel)
                return "SENT"
            except Exception as e:  # any transport error counts as a failed attempt
                last_error = f"{type(e).__name__}: {e}"[:500]
                log.warning(
                    "notification_attempt_failed", notificationId=str(notification_id), attempt=attempt
                )
                if attempt < self.max_attempts:
                    await asyncio.sleep(self.backoff[min(attempt - 1, len(self.backoff) - 1)])
        await self._finish(notification_id, "FAILED", attempt, last_error)
        return "FAILED"

    async def _finish(self, nid: uuid.UUID, status: str, attempts: int, error: str | None) -> None:
        async with self.sessions.begin() as s:
            n = await s.get(NotificationRow, nid)
            if n is None:
                return
            n.status, n.attempts, n.last_error = status, attempts, error
            n.sent_at = self.clock() if status == "SENT" else None

    async def requeue(self, nid: uuid.UUID) -> NotificationRow:
        """BR-5: FAILED → QUEUED, attempts reset. Caller schedules `deliver`."""
        async with self.sessions.begin() as s:
            n = await s.get(NotificationRow, nid)
            if n is None:
                raise LookupError(str(nid))
            if n.status != "FAILED":
                raise ValueError(n.status)
            n.status, n.attempts, n.last_error = "QUEUED", 0, None
            return n

    async def pending_ids(self, created_before: datetime, limit: int = 100) -> list[uuid.UUID]:
        """Sweeper (T-17): QUEUED rows left behind e.g. by a worker restart (older than `created_before`)."""
        async with self.sessions() as s:
            stmt = (
                select(NotificationRow.id)
                .where(NotificationRow.status == "QUEUED", NotificationRow.created_at < created_before)
                .order_by(NotificationRow.created_at)
                .limit(limit)
            )
            return list((await s.scalars(stmt)).all())

    async def count(self) -> int:
        async with self.sessions() as s:
            return int(await s.scalar(select(func.count()).select_from(NotificationRow)) or 0)
