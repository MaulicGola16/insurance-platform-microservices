"""Catalog use cases. `is_admin` drives visibility (BR-2, BR-3); every write runs in one transaction and
bumps the product version (optimistic concurrency, BR-13)."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.core import errors
from app.models.catalog import PlanRow, ProductRow
from app.schemas.catalog import ListQuery, PlanInput, PremiumRuleInput, ProductInput
from app.services.rules import rule_changed, validate_plan, validate_premium_rule
from app.services.views import (
    plan_detail_view,
    premium_rule_view,
    product_summary_view,
    product_view,
)

log = structlog.get_logger()


def utcnow() -> datetime:
    return datetime.now(UTC)


def _visible(product: ProductRow, is_admin: bool) -> list[PlanRow]:
    return list(product.plans) if is_admin else [p for p in product.plans if p.active]


def _plan_input(inp: PlanInput) -> dict[str, Any]:
    data = inp.model_dump(exclude_none=True)
    data.setdefault("exclusions", [])
    data.setdefault("addOns", [])
    return data


class CatalogService:
    def __init__(
        self, engine: AsyncEngine, default_tax_rate: float, clock: Callable[[], datetime] = utcnow
    ) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.default_tax_rate = default_tax_rate
        self.clock = clock

    def _new_rule(self, rule: dict[str, Any], version: int) -> dict[str, Any]:
        return {
            "baseRatePerLakh": rule["baseRatePerLakh"],
            "riskFactorBasis": rule["riskFactorBasis"],
            "riskBands": rule["riskBands"],
            "sumInsuredBands": rule["sumInsuredBands"],
            "taxRate": rule.get("taxRate") if rule.get("taxRate") is not None else self.default_tax_rate,
            "version": version,
            "effectiveFrom": self.clock().isoformat(),
        }

    async def _commit(self, s: AsyncSession) -> None:
        try:
            await s.commit()
        except StaleDataError as e:
            await s.rollback()
            raise errors.concurrent() from e
        except IntegrityError as e:
            await s.rollback()
            if "products_code" in str(e.orig) or "unique" in str(e.orig).lower():
                raise errors.code_taken() from e
            raise

    async def _load_product(self, s: AsyncSession, product_id: uuid.UUID, is_admin: bool) -> ProductRow:
        product = await s.get(ProductRow, product_id)
        if product is None or (not is_admin and not product.active):
            raise errors.not_found("Product")
        return product

    async def _load_plan(self, s: AsyncSession, plan_id: uuid.UUID, is_admin: bool) -> PlanRow:
        plan = (
            await s.execute(
                select(PlanRow).options(selectinload(PlanRow.product)).where(PlanRow.plan_id == plan_id)
            )
        ).scalar_one_or_none()
        if plan is None or (not is_admin and not (plan.product.active and plan.active)):  # BR-2
            raise errors.not_found("Plan")
        return plan

    # ---------------------------------------------------------------- reads
    async def list_products(self, q: ListQuery, is_admin: bool) -> dict[str, Any]:
        conditions = []
        if q.type:
            conditions.append(ProductRow.type == q.type)
        if not (is_admin and q.includeInactive == "true"):  # BR-3
            conditions.append(ProductRow.active.is_(True))
        async with self.sessions() as s:
            total = (
                await s.execute(select(func.count()).select_from(ProductRow).where(*conditions))
            ).scalar_one()
            rows = (
                (
                    await s.execute(
                        select(ProductRow)
                        .where(*conditions)
                        .order_by(ProductRow.name, ProductRow.id)
                        .offset(q.page * q.size)
                        .limit(q.size)
                    )
                )
                .scalars()
                .all()
            )
            items = [product_summary_view(p, _visible(p, is_admin)) for p in rows]
        return {"items": items, "page": q.page, "size": q.size, "total": total}

    async def get_product(self, product_id: uuid.UUID, is_admin: bool) -> dict[str, Any]:
        async with self.sessions() as s:
            product = await self._load_product(s, product_id, is_admin)
            return product_view(product, _visible(product, is_admin))

    async def get_plan(self, plan_id: uuid.UUID, is_admin: bool) -> dict[str, Any]:
        async with self.sessions() as s:
            plan = await self._load_plan(s, plan_id, is_admin)
            return plan_detail_view(plan.product, plan)

    # ---------------------------------------------------------------- product writes
    async def create_product(self, inp: ProductInput) -> dict[str, Any]:
        now = self.clock()
        product = ProductRow(
            id=uuid.uuid4(),
            code=inp.code,
            type=inp.type,
            name=inp.name,
            description=inp.description,
            active=True,
            created_at=now,
            updated_at=now,
            plans=[],
        )
        async with self.sessions() as s:
            s.add(product)
            await self._commit(s)
        log.info("catalog.product_created", productId=str(product.id), code=product.code)
        return product_view(product, [])

    async def update_product(self, product_id: uuid.UUID, inp: ProductInput) -> dict[str, Any]:
        async with self.sessions() as s:
            product = await self._load_product(s, product_id, True)
            changed = [f for f in ("code", "type") if getattr(inp, f) != getattr(product, f)]
            if changed:  # BR-1: immutable after creation
                raise errors.validation(
                    [{"field": f, "issue": "cannot be changed after creation"} for f in changed]
                )
            product.name = inp.name
            product.description = inp.description
            product.updated_at = self.clock()
            await self._commit(s)
            return product_view(product, list(product.plans))

    async def set_status(self, product_id: uuid.UUID, active: bool) -> dict[str, Any]:
        async with self.sessions() as s:  # BR-10: deactivate instead of delete
            product = await self._load_product(s, product_id, True)
            product.active = active
            product.updated_at = self.clock()
            await self._commit(s)
            log.info("catalog.product_status", productId=str(product_id), active=active)
            return product_view(product, list(product.plans))

    # ---------------------------------------------------------------- plan writes
    async def add_plan(self, product_id: uuid.UUID, inp: PlanInput) -> dict[str, Any]:
        data = _plan_input(inp)
        async with self.sessions() as s:
            product = await self._load_product(s, product_id, True)
            validate_plan(product.type, data)
            plan = PlanRow(
                plan_id=uuid.uuid4(),
                position=len(product.plans),
                name=data["name"],
                description=data.get("description"),
                active=data.get("active", True),
                coverage=data["coverage"],
                exclusions=data["exclusions"],
                sum_insured_options=data["sumInsuredOptions"],
                term_options_months=data["termOptionsMonths"],
                add_ons=data["addOns"],
                premium_rule=self._new_rule(data["premiumRule"], 1),
            )
            product.plans.append(plan)
            product.updated_at = self.clock()
            await self._commit(s)
            log.info("catalog.plan_created", productId=str(product_id), planId=str(plan.plan_id))
            return plan_detail_view(product, plan)

    async def update_plan(self, plan_id: uuid.UUID, inp: PlanInput) -> dict[str, Any]:
        data = _plan_input(inp)
        async with self.sessions() as s:
            plan = await self._load_plan(s, plan_id, True)
            product = plan.product
            validate_plan(product.type, data)
            stored = plan.premium_rule
            incoming = {**data["premiumRule"]}
            if incoming.get("taxRate") is None:
                incoming["taxRate"] = self.default_tax_rate
            new_rule = (
                self._new_rule(incoming, stored["version"] + 1) if rule_changed(stored, incoming) else stored
            )
            plan.name = data["name"]
            plan.description = data.get("description")
            plan.active = data.get("active", plan.active)
            plan.coverage = data["coverage"]
            plan.exclusions = data["exclusions"]
            plan.sum_insured_options = data["sumInsuredOptions"]
            plan.term_options_months = data["termOptionsMonths"]
            plan.add_ons = data["addOns"]
            plan.premium_rule = new_rule
            product.updated_at = self.clock()  # bumps the product version → concurrent edits conflict
            await self._commit(s)
            if new_rule["version"] != stored["version"]:
                log.info("catalog.rule_updated", planId=str(plan_id), version=new_rule["version"])
            return plan_detail_view(product, plan)

    async def replace_rule(self, plan_id: uuid.UUID, inp: PremiumRuleInput) -> dict[str, Any]:
        rule = inp.model_dump(exclude_none=True)
        async with self.sessions() as s:
            plan = await self._load_plan(s, plan_id, True)
            validate_premium_rule(plan.product.type, rule, plan.sum_insured_options)
            plan.premium_rule = self._new_rule(rule, plan.premium_rule["version"] + 1)  # BR-9: always bumps
            plan.product.updated_at = self.clock()
            await self._commit(s)
            log.info("catalog.rule_updated", planId=str(plan_id), version=plan.premium_rule["version"])
            return premium_rule_view(plan.premium_rule)
