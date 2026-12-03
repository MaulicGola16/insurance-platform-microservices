"""HTTP routes for policy.yaml. Thin: parse → service → respond."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.security import Principal, require_service, require_user
from app.schemas.policy import CancelRequest, Policy, PolicyPage, PurchaseRequest, RenewRequest
from app.services.policy_service import PolicyService

router = APIRouter()
User = Annotated[Principal, Depends(require_user)]
Service = Annotated[Principal, Depends(require_service)]


def svc(request: Request) -> PolicyService:
    service: PolicyService = request.app.state.policy_service
    return service


Svc = Annotated[PolicyService, Depends(svc)]


@router.post("/policies", status_code=201, response_model=Policy)
async def purchase(body: PurchaseRequest, caller: User, s: Svc) -> Policy:
    return await s.purchase(body, caller)


@router.get("/policies", response_model=PolicyPage)
async def list_policies(
    caller: User,
    s: Svc,
    status: Annotated[Literal["PENDING_PAYMENT", "ACTIVE", "EXPIRED", "CANCELLED"] | None, Query()] = None,
    customerId: Annotated[UUID | None, Query()] = None,
    productType: Annotated[Literal["HEALTH", "MOTOR", "LIFE"] | None, Query()] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    return await s.list(caller, status, customerId, productType, page, size)


@router.get("/policies/{policyId}", response_model=Policy)
async def get_policy(policyId: UUID, caller: User, s: Svc) -> Policy:
    return await s.get(policyId, caller)


@router.get("/policies/{policyId}/document")
async def download(policyId: UUID, caller: User, s: Svc) -> Response:
    number, data = await s.document(policyId, caller)
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{number}.pdf"'},
    )


@router.post("/policies/{policyId}/renew", status_code=201, response_model=Policy)
async def renew(policyId: UUID, body: RenewRequest, caller: User, s: Svc) -> Policy:
    return await s.renew(policyId, body.quoteId, caller)


@router.post("/policies/{policyId}/cancel", response_model=Policy)
async def cancel(policyId: UUID, body: CancelRequest, caller: User, s: Svc) -> Policy:
    return await s.cancel(policyId, body.reason, caller)


@router.get("/internal/policies/{policyId}", response_model=Policy)
async def internal_get(policyId: UUID, _caller: Service, s: Svc) -> Policy:
    return await s.internal_get(policyId)


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    state = request.app.state
    checks: dict[str, str] = {}
    try:
        async with state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["db"] = "UP"
    except Exception:
        checks["db"] = "DOWN"
    bus = state.bus
    if bus is None:
        checks["rabbit"] = "DISABLED"
    else:
        checks["rabbit"] = "UP" if bus.connection is not None and not bus.connection.is_closed else "DOWN"
    store = state.store
    checks["storage"] = "UP" if await store.check() else "DOWN"  # informational: PDFs are retried
    checks["storageBackend"] = store.backend
    up = checks["db"] == "UP" and checks["rabbit"] != "DOWN"
    return JSONResponse({"status": "UP" if up else "DOWN", "checks": checks}, status_code=200 if up else 503)
