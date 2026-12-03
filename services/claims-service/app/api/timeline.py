"""Claim timeline and status notes (BR-19).

Customers see their own claim's customer-visible entries; staff (assigned AGENT, ADMIN) see everything and can add
notes, optionally internal. Claims filed before the timeline existed get a synthesised FILED entry.
"""

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.api.claims import CLAIM_NOT_FOUND, FORBIDDEN, Db, User, add_event, can_view
from app.models.claim import ClaimEventRow, ClaimRow
from app.schemas.claim import NoteRequest

router = APIRouter(tags=["timeline"])

STAFF = ("AGENT", "ADMIN")


def event_view(e: ClaimEventRow, staff: bool) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": e.id, "kind": e.kind, "status": e.status, "note": e.note, "createdAt": e.created_at,
        "actorRole": e.actor_role,
    }
    if staff:
        view["visibleToCustomer"] = e.visible_to_customer
        view["actorId"] = e.actor_id
    return view


async def _visible_claim(session: Db, claim_id: uuid.UUID, caller: Any) -> ClaimRow:
    row = await session.get(ClaimRow, claim_id)
    if row is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)
    if not can_view(caller, row):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    return row


@router.get("/claims/{claim_id}/timeline", responses={403: {"description": "Forbidden"}, 404: {"description": "Not found"}})
async def get_timeline(claim_id: uuid.UUID, caller: User, session: Db):
    row = await _visible_claim(session, claim_id, caller)
    staff = caller.role in STAFF
    stmt = select(ClaimEventRow).where(ClaimEventRow.claim_id == claim_id)
    if not staff:
        stmt = stmt.where(ClaimEventRow.visible_to_customer.is_(True))
    events = (await session.scalars(stmt.order_by(ClaimEventRow.created_at))).all()
    items = [event_view(e, staff) for e in events]
    if not any(e.kind == "FILED" for e in events):
        items.insert(0, {"id": None, "kind": "FILED", "status": "SUBMITTED", "note": None,
                         "createdAt": row.created_at, "actorRole": "CUSTOMER"})
    return {"claimId": claim_id, "items": items}


@router.get("/claims/audit/events", responses={403: {"description": "Admin only"}})
async def audit_events(caller: User, session: Db, kind: str | None = None, size: int = 100):
    """Audit feed (ADMIN): every recorded claim event, newest first, with the claim number."""
    if caller.role != "ADMIN":
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    stmt = (
        select(ClaimEventRow, ClaimRow.claim_number)
        .join(ClaimRow, ClaimRow.id == ClaimEventRow.claim_id)
        .order_by(ClaimEventRow.created_at.desc())
        .limit(max(1, min(size, 500)))
    )
    if kind:
        stmt = stmt.where(ClaimEventRow.kind == kind)
    rows = (await session.execute(stmt)).all()
    return {"items": [event_view(e, True) | {"claimId": e.claim_id, "claimNumber": number} for e, number in rows]}


@router.post("/claims/{claim_id}/notes", status_code=201, responses={403: {"description": "Staff only"}, 404: {"description": "Not found"}})
async def add_note(claim_id: uuid.UUID, body: NoteRequest, caller: User, session: Db):
    if caller.role not in STAFF:
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    await _visible_claim(session, claim_id, caller)
    add_event(session, claim_id, "NOTE", caller, note=body.note.strip(), visible=body.visibleToCustomer)
    await session.commit()
    latest = (await session.scalars(
        select(ClaimEventRow).where(ClaimEventRow.claim_id == claim_id).order_by(ClaimEventRow.created_at.desc()).limit(1)
    )).first()
    assert latest is not None
    return event_view(latest, True)
