import asyncio
import os

from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from app.models.claim import Base


async def run_async():
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.begin() as connection:
        await connection.run_sync(lambda sync: context.configure(connection=sync, target_metadata=Base.metadata))
        await connection.run_sync(lambda sync: context.run_migrations())
    await engine.dispose()

asyncio.run(run_async())
