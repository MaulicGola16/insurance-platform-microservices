"""Demo data (ADR-0004): idempotent seed of a few policies for the fixed demo users.

Premiums match what quote-service computes for the catalog seed plans, so the data is consistent:
- Health Secure Silver, ₹5L, age 40, ROOM_RENT_WAIVER, 12 m → 1,076,569 paise (spec worked example)
- Motor Comprehensive, ₹5L IDV, vehicle age 7, ZERO_DEP, 12 m → 2,345,250 paise
- Life Term Basic, ₹1Cr, age 35, 12 m → 892,080 paise
Run: `python -m app.seed` (needs DATABASE_URL) or set SEED_ON_START=true.
"""

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.policy import PolicyRow
from app.services import rules

ASHA = uuid.UUID("c0000000-0000-4000-8000-000000000001")
RAVI = uuid.UUID("c0000000-0000-4000-8000-000000000002")
AGENT_ANITA = uuid.UUID("a0000000-0000-4000-8000-000000000002")

HEALTH_PRODUCT = "a1c0ffee-0001-4000-8000-000000000001"
MOTOR_PRODUCT = "a1c0ffee-0002-4000-8000-000000000002"
LIFE_PRODUCT = "a1c0ffee-0003-4000-8000-000000000003"

SEED_POLICIES: list[dict[str, Any]] = [
    {  # Asha: active health policy (has a policy number + PDF once the sweep runs)
        "id": uuid.UUID("d0000000-0000-4000-8000-000000000001"),
        "quote_id": uuid.UUID("e0000000-0000-4000-8000-000000000001"),
        "customer_id": ASHA,
        "agent_id": AGENT_ANITA,
        "product_type": "HEALTH",
        "product_id": HEALTH_PRODUCT,
        "plan_id": uuid.UUID("b2c0ffee-0001-4000-8000-0000000000a1"),
        "plan_name": "Silver",
        "sum_insured": 50_000_000,
        "premium_amount": 1_076_569,
        "term_months": 12,
        "status": "ACTIVE",
        "start_days_ago": 100,
    },
    {  # Asha: motor policy waiting for payment
        "id": uuid.UUID("d0000000-0000-4000-8000-000000000002"),
        "quote_id": uuid.UUID("e0000000-0000-4000-8000-000000000002"),
        "customer_id": ASHA,
        "agent_id": AGENT_ANITA,
        "product_type": "MOTOR",
        "product_id": MOTOR_PRODUCT,
        "plan_id": uuid.UUID("b2c0ffee-0004-4000-8000-0000000000b2"),
        "plan_name": "Comprehensive",
        "sum_insured": 50_000_000,
        "premium_amount": 2_345_250,
        "term_months": 12,
        "status": "PENDING_PAYMENT",
    },
    {  # Ravi: cancelled life policy (never paid)
        "id": uuid.UUID("d0000000-0000-4000-8000-000000000003"),
        "quote_id": uuid.UUID("e0000000-0000-4000-8000-000000000003"),
        "customer_id": RAVI,
        "agent_id": None,
        "product_type": "LIFE",
        "product_id": LIFE_PRODUCT,
        "plan_id": uuid.UUID("b2c0ffee-0005-4000-8000-0000000000c1"),
        "plan_name": "Term Basic",
        "sum_insured": 1_000_000_000,
        "premium_amount": 892_080,
        "term_months": 12,
        "status": "CANCELLED",
        "nominee": ("Meera Kumar", "Spouse"),
    },
]


async def seed(sessions: async_sessionmaker[AsyncSession], clock: Callable[[], datetime]) -> int:
    """Inserts the demo policies that are missing. Never touches existing rows. Returns rows inserted."""
    now = clock()
    inserted = 0
    async with sessions.begin() as s:
        for spec in SEED_POLICIES:
            if await s.get(PolicyRow, spec["id"]) is not None:
                continue
            p = PolicyRow(
                id=spec["id"],
                quote_id=spec["quote_id"],
                customer_id=spec["customer_id"],
                agent_id=spec["agent_id"],
                product_type=spec["product_type"],
                product_id=spec["product_id"],
                plan_id=spec["plan_id"],
                plan_name=spec["plan_name"],
                sum_insured=spec["sum_insured"],
                premium_amount=spec["premium_amount"],
                currency="INR",
                term_months=spec["term_months"],
                status=spec["status"],
                failed_payment_count=0,
                payment_due_by=now + timedelta(hours=24),
                created_at=now,
                updated_at=now,
            )
            if "nominee" in spec:
                p.nominee_name, p.nominee_relationship = spec["nominee"]
            if spec["status"] == "ACTIVE":
                start = now.date() - timedelta(days=int(spec["start_days_ago"]))
                seq = int(await s.scalar(text("SELECT nextval('policy_number_seq')")) or 0)
                p.start_date = start
                p.end_date = rules.end_date(start, p.term_months)
                p.policy_number = rules.policy_number(p.product_type, start.year, seq)
            if spec["status"] == "CANCELLED":
                p.cancellation_reason = "UNPAID_TIMEOUT"
                p.cancelled_at = now
            s.add(p)
            inserted += 1
    return inserted


async def _main() -> None:
    from app.core.config import get_settings

    engine = create_async_engine(get_settings().database_url)
    try:
        n = await seed(async_sessionmaker(engine, expire_on_commit=False), lambda: datetime.now(UTC))
        print(f"seeded {n} policies")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
