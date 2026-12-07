"""Notification log + admin routes (T-19..T-24). /templates is registered before /{notificationId}."""

import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.core import errors
from app.core.security import Principal, require_admin, require_user
from app.models.notification import NotificationRow, TemplateRow
from app.services import rendering
from app.services.notifier import Notifier
from app.services.templates import TEMPLATE_CODES, sample_context

router = APIRouter(prefix="/notifications", tags=["notifications"])
User = Annotated[Principal, Depends(require_user)]
Admin = Annotated[Principal, Depends(require_admin)]


def notifier(request: Request) -> Notifier:
    n: Notifier = request.app.state.notifier
    return n


Svc = Annotated[Notifier, Depends(notifier)]


def mask(to: str) -> str:
    """BR-8: a***@example.com / +91******3210."""
    if "@" in to:
        local, domain = to.split("@", 1)
        return f"{local[:1]}***@{domain}"
    return to[:3] + "*" * max(len(to) - 7, 0) + to[-4:] if len(to) > 7 else "*" * len(to)


def to_view(n: NotificationRow, admin: bool) -> dict[str, Any]:
    return {
        "id": str(n.id),
        "userId": str(n.user_id),
        "channel": n.channel,
        "template": n.template,
        "to": n.to if admin else mask(n.to),
        "subject": n.subject,
        "body": n.body,
        "status": n.status,
        "attempts": n.attempts,
        "lastError": n.last_error,
        "sourceEventId": str(n.source_event_id),
        "createdAt": n.created_at.isoformat(),
        "sentAt": n.sent_at.isoformat() if n.sent_at else None,
    }


@router.get("")
async def list_notifications(
    caller: User,
    svc: Svc,
    userId: uuid.UUID | None = None,
    channel: Literal["EMAIL", "SMS"] | None = None,
    status: Literal["QUEUED", "SENT", "FAILED"] | None = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    if not caller.is_admin:
        if userId is not None and str(userId) != caller.sub:
            raise errors.forbidden("You can only list your own notifications")
        userId = uuid.UUID(caller.sub)
    conds = []
    if userId is not None:
        conds.append(NotificationRow.user_id == userId)
    if channel:
        conds.append(NotificationRow.channel == channel)
    if status:
        conds.append(NotificationRow.status == status)
    async with svc.sessions() as s:
        total = await s.scalar(select(func.count()).select_from(NotificationRow).where(*conds))
        rows = await s.scalars(
            select(NotificationRow)
            .where(*conds)
            .order_by(NotificationRow.created_at.desc(), NotificationRow.id)
            .offset(page * size)
            .limit(size)
        )
        items = [to_view(n, caller.is_admin) for n in rows]
    return {"items": items, "page": page, "size": size, "total": int(total or 0)}


# ------------------------------------------------------------------ templates (ADMIN)
class TemplateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Literal["EMAIL", "SMS"]
    subject: Annotated[str, Field(max_length=500)] | None = None
    bodyTemplate: Annotated[str, Field(min_length=1, max_length=10000)]


def template_view(t: TemplateRow) -> dict[str, Any]:
    return {
        "code": t.code,
        "channel": t.channel,
        "subject": t.subject,
        "bodyTemplate": t.body_template,
        "updatedAt": t.updated_at.isoformat(),
    }


@router.get("/templates")
async def list_templates(_: Admin, svc: Svc) -> dict[str, Any]:
    async with svc.sessions() as s:
        rows = await s.scalars(select(TemplateRow).order_by(TemplateRow.code, TemplateRow.channel))
        return {"items": [template_view(t) for t in rows]}


_CODE = re.compile(r"^[A-Z_]{3,40}$")


@router.put("/templates/{code}")
async def update_template(code: str, body: TemplateUpdate, _: Admin, svc: Svc) -> dict[str, Any]:
    if not _CODE.match(code) or code not in TEMPLATE_CODES:
        raise errors.validation("code", f"must be one of {', '.join(TEMPLATE_CODES)}")
    ctx = sample_context(code)
    # BR-7: compile + trial render in the sandbox before saving; the old version stays on failure
    if body.subject:
        rendering.validate(body.subject, ctx, html=False)
    rendering.validate(body.bodyTemplate, ctx, html=body.channel == "EMAIL")
    async with svc.sessions.begin() as s:
        t = await s.get(TemplateRow, (code, body.channel))
        if t is None:
            t = TemplateRow(
                code=code, channel=body.channel, body_template=body.bodyTemplate, updated_at=datetime.now(UTC)
            )
            s.add(t)
        t.subject = body.subject if body.channel == "EMAIL" else None
        t.body_template = body.bodyTemplate
        t.updated_at = datetime.now(UTC)
        return template_view(t)


# ------------------------------------------------------------------ single notification
async def _load(svc: Notifier, nid: uuid.UUID) -> NotificationRow:
    async with svc.sessions() as s:
        n = await s.get(NotificationRow, nid)
    if n is None:
        raise errors.not_found()
    return n


@router.get("/{notificationId}")
async def get_notification(notificationId: uuid.UUID, caller: User, svc: Svc) -> dict[str, Any]:
    n = await _load(svc, notificationId)
    if not caller.is_admin and str(n.user_id) != caller.sub:
        raise errors.not_found()  # constitution rule 6: never reveal other users' notifications
    return to_view(n, caller.is_admin)


@router.post("/{notificationId}/retry", status_code=202)
async def retry(notificationId: uuid.UUID, _: Admin, svc: Svc, background: BackgroundTasks) -> JSONResponse:
    try:
        n = await svc.requeue(notificationId)
    except LookupError as e:
        raise errors.not_found() from e
    except ValueError as e:
        raise errors.invalid_state(f"Only FAILED notifications can be retried (status {e})") from e
    background.add_task(svc.deliver, notificationId)
    return JSONResponse(to_view(n, admin=True), status_code=202)
