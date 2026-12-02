"""Idempotent demo users for local development (no real data exists).

Usage: python -m app.seed   (needs DATABASE_URL, JWT_PRIVATE_KEY_PATH, JWT_KEY_ID) — or SEED_ON_START=true.
All demo accounts share the LOCAL-ONLY password below. Never run against a shared environment.
"""

import asyncio
import uuid
from datetime import date

import structlog
from sqlalchemy import select

from app.models.user import User
from app.services.auth_service import AuthService

log = structlog.get_logger()

DEMO_PASSWORD = "Demo@12345"  # noqa: S105 — documented local-only demo credential
ADMIN_ID = uuid.UUID("a0000000-0000-4000-8000-000000000001")
AGENT_ID = uuid.UUID("a0000000-0000-4000-8000-000000000002")
ASHA_ID = uuid.UUID("c0000000-0000-4000-8000-000000000001")
RAVI_ID = uuid.UUID("c0000000-0000-4000-8000-000000000002")

DEMO_USERS = [
    {"id": ADMIN_ID, "email": "admin@example.local", "full_name": "Demo Admin", "role": "ADMIN"},
    {
        "id": AGENT_ID,
        "email": "agent@example.local",
        "full_name": "Priya Agent",
        "role": "AGENT",
        "phone": "+919800000002",
    },
    {
        "id": ASHA_ID,
        "email": "asha@example.local",
        "full_name": "Asha Rao",
        "role": "CUSTOMER",
        "phone": "+919876543210",
        "date_of_birth": date(1986, 3, 14),
        "assigned_agent_id": AGENT_ID,
    },
    {
        "id": RAVI_ID,
        "email": "ravi@example.local",
        "full_name": "Ravi Kumar",
        "role": "CUSTOMER",
        "date_of_birth": date(1992, 11, 2),
    },
]


async def seed_demo_users(svc: AuthService) -> int:
    """Inserts each demo user only if its id and email are both unused. Returns the number inserted."""
    password_hash = await svc.passwords.hash(DEMO_PASSWORD)
    inserted = 0
    async with svc.sessions.begin() as s:
        for spec in DEMO_USERS:  # order matters: the agent exists before Asha references it
            taken = (
                await s.scalars(select(User).where((User.id == spec["id"]) | (User.email == spec["email"])))
            ).first()
            if taken is not None:
                continue
            now = svc.clock()
            s.add(
                User(
                    password_hash=password_hash,
                    status="ACTIVE",
                    failed_login_count=0,
                    created_at=now,
                    updated_at=now,
                    **spec,
                )
            )
            await s.flush()
            inserted += 1
    log.info("seed.users", inserted=inserted)
    return inserted


async def _main() -> None:
    from app.main import create_app

    app = create_app()
    svc: AuthService = app.state.auth_service
    print(f"seeded {await seed_demo_users(svc)} demo user(s)")
    await app.state.engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
