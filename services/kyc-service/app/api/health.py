from fastapi import APIRouter, Request
from sqlalchemy import text

router = APIRouter()


@router.get("/health")
async def health(request: Request):
    async with request.app.state.sessions() as session:
        await session.execute(text("SELECT 1"))
    store = request.app.state.store
    storage = "UP" if await store.check() else "DOWN"
    return {"status": "UP", "checks": {"postgres": "UP", "storage": storage, "storageBackend": store.backend}}
