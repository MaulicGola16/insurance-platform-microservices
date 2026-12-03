"""One-off: copy claim documents stored on the local volume into the configured object store (Azure Blob).

Usage (inside the claims-service container, with AZURE_STORAGE_* set):
    python -m app.migrate_storage
Every document not yet in the store is uploaded from the local volume; legacy absolute paths are rewritten
to the object key. Idempotent: documents already in the store are skipped. Local files are left in place.
"""

import asyncio
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.models.claim import ClaimDocumentRow
from app.services.object_store import build_store, prepare
from app.services.storage_keys import storage_key


async def migrate() -> tuple[int, int]:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    moved = missing = 0
    async with httpx.AsyncClient(timeout=settings.storage_timeout_seconds) as http:
        store = build_store(
            http,
            settings.document_storage_path,
            settings.azure_storage_account_name,
            settings.azure_storage_account_key,
            settings.azure_storage_container,
            settings.azure_storage_blob_endpoint,
        )
        await prepare(store)
        root = Path(settings.document_storage_path)
        async with sessions.begin() as s:
            for row in (await s.scalars(select(ClaimDocumentRow))).all():
                key = storage_key(row.storage_path, settings.document_storage_path)
                path = root / key
                if await store.get(key) is not None:
                    row.storage_path = key  # already in the store
                    continue
                if not path.is_file():
                    missing += 1
                    continue
                await store.put(key, path.read_bytes(), row.content_type)
                row.storage_path = key
                moved += 1
    await engine.dispose()
    return moved, missing


if __name__ == "__main__":
    moved, missing = asyncio.run(migrate())
    print(f"migrated={moved} missing_local_file={missing}")
