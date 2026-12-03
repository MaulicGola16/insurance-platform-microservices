"""Idempotent dummy-data seed: inserts a demo product only if its `code` is absent, so admin edits are never
overwritten. Every seeded plan passes the same validation as the API."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.models.catalog import PlanRow, ProductRow
from app.seed_data import SEED_PRODUCTS
from app.seed_data_extra import EXTRA_PRODUCTS
from app.services.rules import validate_plan


async def seed_catalog(engine: AsyncEngine, now: datetime | None = None, extras: bool = True) -> int:
    """Core demo products, plus the extra catalogue (seed_data_extra) unless `extras=False` (core tests)."""
    now = now or datetime.now(UTC)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    inserted = 0
    async with sessions.begin() as s:
        for p in [*SEED_PRODUCTS, *(EXTRA_PRODUCTS if extras else [])]:
            if (await s.execute(select(ProductRow.id).where(ProductRow.code == p["code"]))).first():
                continue
            for plan in p["plans"]:
                validate_plan(p["type"], plan)
            s.add(
                ProductRow(
                    id=uuid.UUID(p["id"]),
                    code=p["code"],
                    type=p["type"],
                    name=p["name"],
                    description=p.get("description"),
                    active=True,
                    created_at=now,
                    updated_at=now,
                    plans=[
                        PlanRow(
                            plan_id=uuid.UUID(plan["planId"]),
                            position=i,
                            name=plan["name"],
                            description=plan.get("description"),
                            active=True,
                            coverage=plan["coverage"],
                            exclusions=plan["exclusions"],
                            sum_insured_options=plan["sumInsuredOptions"],
                            term_options_months=plan["termOptionsMonths"],
                            add_ons=plan["addOns"],
                            premium_rule={
                                **plan["premiumRule"],
                                "version": 1,
                                "effectiveFrom": now.isoformat(),
                            },
                        )
                        for i, plan in enumerate(p["plans"])
                    ],
                )
            )
            inserted += 1
    return inserted
