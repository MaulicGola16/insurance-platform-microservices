"""Routes per catalog.yaml. GETs are public (optional auth); writes need ADMIN."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import ValidationError

from app.core import errors
from app.core.security import Principal, optional_user, require_admin
from app.schemas.catalog import ListQuery, PlanInput, PremiumRuleInput, ProductInput, StatusInput
from app.services.catalog_service import CatalogService

router = APIRouter(prefix="/catalog", tags=["catalog"])

Optional = Annotated[Principal | None, Depends(optional_user)]
Admin = Annotated[Principal, Depends(require_admin)]


def service(request: Request) -> CatalogService:
    svc: CatalogService = request.app.state.catalog_service
    return svc


Svc = Annotated[CatalogService, Depends(service)]


def parse_id(value: str, what: str) -> uuid.UUID:
    """Malformed ids are simply "not found" (no 400 leak of id format)."""
    try:
        return uuid.UUID(value)
    except ValueError as e:
        raise errors.not_found(what) from e


def is_admin(p: Principal | None) -> bool:
    return p is not None and p.is_admin


@router.get("/products")
async def list_products(request: Request, caller: Optional, svc: Svc) -> dict[str, Any]:
    try:
        q = ListQuery.model_validate(dict(request.query_params))
    except ValidationError as e:
        raise errors.validation(
            [
                {"field": ".".join(str(p) for p in err["loc"]) or "(query)", "issue": err["msg"]}
                for err in e.errors()
            ]
        ) from e
    return await svc.list_products(q, is_admin(caller))


@router.post("/products", status_code=201)
async def create_product(_admin: Admin, body: ProductInput, svc: Svc) -> dict[str, Any]:
    return await svc.create_product(body)


@router.get("/products/{productId}")
async def get_product(productId: str, caller: Optional, svc: Svc) -> dict[str, Any]:
    return await svc.get_product(parse_id(productId, "Product"), is_admin(caller))


@router.put("/products/{productId}")
async def update_product(productId: str, _admin: Admin, body: ProductInput, svc: Svc) -> dict[str, Any]:
    return await svc.update_product(parse_id(productId, "Product"), body)


@router.patch("/products/{productId}/status")
async def set_status(productId: str, _admin: Admin, body: StatusInput, svc: Svc) -> dict[str, Any]:
    return await svc.set_status(parse_id(productId, "Product"), body.active)


@router.post("/products/{productId}/plans", status_code=201)
async def add_plan(productId: str, _admin: Admin, body: PlanInput, svc: Svc) -> dict[str, Any]:
    return await svc.add_plan(parse_id(productId, "Product"), body)


@router.get("/plans/{planId}")
async def get_plan(planId: str, caller: Optional, svc: Svc, response: Response) -> dict[str, Any]:
    plan = await svc.get_plan(parse_id(planId, "Plan"), is_admin(caller))
    response.headers["Cache-Control"] = "no-store" if is_admin(caller) else "public, max-age=30"
    return plan


@router.put("/plans/{planId}")
async def update_plan(planId: str, _admin: Admin, body: PlanInput, svc: Svc) -> dict[str, Any]:
    return await svc.update_plan(parse_id(planId, "Plan"), body)


@router.put("/plans/{planId}/premium-rule")
async def replace_rule(planId: str, _admin: Admin, body: PremiumRuleInput, svc: Svc) -> dict[str, Any]:
    return await svc.replace_rule(parse_id(planId, "Plan"), body)
