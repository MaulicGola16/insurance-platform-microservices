"""`python -m app.seed` — insert the demo catalog into DATABASE_URL (idempotent; local/dev only)."""

import asyncio

from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.services.seeding import seed_catalog


async def _main() -> None:
    engine = create_async_engine(get_settings().database_url)
    try:
        print(f"seeded {await seed_catalog(engine)} product(s)")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
