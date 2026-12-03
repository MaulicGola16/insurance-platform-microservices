"""Guardrail event log (ADR-0009). Identical copy in every AI service — edit all copies together.

A row says what an AI guardrail did (blocked a prompt, redacted a reply) or which record an AI flow read
for whom.
Never store prompts, replies or record contents here: `detail` is small, PII-masked metadata only.
"""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import Column, DateTime, Index, MetaData, Table, Text, Uuid, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.ai_guardrails import mask_pii

log = structlog.get_logger()

KINDS = (
    "PROMPT_BLOCKED",
    "UNTRUSTED_CONTENT",
    "RECORD_ACCESS",
    "OUTPUT_REDACTED",
    "OUTPUT_UNVERIFIED",
    "OUTPUT_BLOCKED",
    "OUTPUT_INVALID",
)
OUTCOMES = ("ALLOWED", "DENIED", "BLOCKED", "REDACTED", "FLAGGED")

metadata = MetaData()
guardrail_event = Table(
    "guardrail_event",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("outcome", Text, nullable=False),
    Column("actor_id", Text, nullable=True),
    Column("actor_role", Text, nullable=True),
    Column("resource_type", Text, nullable=True),
    Column("resource_id", Text, nullable=True),
    Column("detail", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_guardrail_event_created", "created_at"),
    Index("ix_guardrail_event_kind_created", "kind", "created_at"),
)


def _clean_detail(detail: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (detail or {}).items():
        if isinstance(v, str):
            out[k] = mask_pii(v)[:300]
        elif isinstance(v, list):
            out[k] = [mask_pii(str(x))[:120] for x in v[:20]]
        elif v is None or isinstance(v, bool | int | float):
            out[k] = v
    return out


def event_row(
    kind: str,
    outcome: str,
    *,
    actor_id: str | None = None,
    actor_role: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    detail: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if kind not in KINDS or outcome not in OUTCOMES:
        raise ValueError(f"unknown guardrail event {kind}/{outcome}")
    return {
        "id": uuid.uuid4(),
        "kind": kind,
        "outcome": outcome,
        "actor_id": actor_id,
        "actor_role": actor_role,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "detail": _clean_detail(detail),
        "created_at": now or datetime.now(UTC),
    }


class GuardrailLog:
    """Writes are best effort: a failed audit write is logged and never breaks the user's request."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], service: str) -> None:
        self.sessions = sessions
        self.service = service

    async def record(self, kind: str, outcome: str, **kwargs: Any) -> None:
        await self.record_many([event_row(kind, outcome, **kwargs)])

    async def record_many(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        for r in rows:
            log.info("guardrail.event", kind=r["kind"], outcome=r["outcome"], resourceType=r["resource_type"])
        try:
            async with self.sessions.begin() as s:
                await s.execute(guardrail_event.insert(), rows)
        except (SQLAlchemyError, OSError, TimeoutError) as e:  # audit must not break the request
            log.error("guardrail.event_write_failed", error=type(e).__name__)

    async def list(
        self, kind: str | None, outcome: str | None, since: datetime | None, page: int, size: int
    ) -> dict[str, Any]:
        q = select(guardrail_event)
        count = select(func.count()).select_from(guardrail_event)
        for col, val in (("kind", kind), ("outcome", outcome)):
            if val:
                q = q.where(guardrail_event.c[col] == val)
                count = count.where(guardrail_event.c[col] == val)
        if since:
            q = q.where(guardrail_event.c.created_at >= since)
            count = count.where(guardrail_event.c.created_at >= since)
        summary_q = select(guardrail_event.c.kind, guardrail_event.c.outcome, func.count()).group_by(
            guardrail_event.c.kind, guardrail_event.c.outcome
        )
        if since:
            summary_q = summary_q.where(guardrail_event.c.created_at >= since)
        async with self.sessions() as s:
            total = (await s.execute(count)).scalar_one()
            ordered = q.order_by(guardrail_event.c.created_at.desc()).offset(page * size).limit(size)
            rows = (await s.execute(ordered)).mappings().all()
            summary = (await s.execute(summary_q)).all()
        return {
            "service": self.service,
            "items": [self.view(r) for r in rows],
            "total": total,
            "page": page,
            "size": size,
            "summary": [{"kind": k, "outcome": o, "count": c} for k, o, c in summary],
        }

    def view(self, r: Any) -> dict[str, Any]:
        created = r["created_at"]
        return {
            "id": str(r["id"]),
            "service": self.service,
            "kind": r["kind"],
            "outcome": r["outcome"],
            "actorId": r["actor_id"],
            "actorRole": r["actor_role"],
            "resourceType": r["resource_type"],
            "resourceId": r["resource_id"],
            "detail": r["detail"] or {},
            "createdAt": created.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        }


def build_router(path: str, require_admin: Callable[..., Awaitable[Any]]) -> APIRouter:
    """GET <path> for admins. The app must set `app.state.guardrails` to a GuardrailLog."""
    router = APIRouter()

    @router.get(path)
    async def list_guardrail_events(
        request: Request,
        _admin: Any = Depends(require_admin),  # noqa: B008
        kind: str | None = Query(None, pattern="^[A-Z_]{3,40}$"),
        outcome: str | None = Query(None, pattern="^[A-Z_]{3,20}$"),
        since: datetime | None = None,
        page: int = Query(0, ge=0, le=10000),
        size: int = Query(50, ge=1, le=200),
    ) -> dict[str, Any]:
        glog: GuardrailLog = request.app.state.guardrails
        return await glog.list(kind, outcome, since, page, size)

    return router
