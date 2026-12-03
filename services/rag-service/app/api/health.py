"""GET /health → {status, checks: {postgres, llm}}. llm = mode, not a live probe."""

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    state = request.app.state
    checks: dict[str, Any] = {}
    try:
        async with state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["postgres"] = "UP"
    except Exception:
        checks["postgres"] = "DOWN"
    checks["llm"] = "AZURE_OPENAI" if state.settings.use_azure else "LOCAL_FALLBACK"
    store = state.store
    checks["storage"] = "UP" if await store.check() else "DOWN"  # informational: search/ask still work
    checks["storageBackend"] = store.backend
    up = checks["postgres"] == "UP"
    return JSONResponse({"status": "UP" if up else "DOWN", "checks": checks}, status_code=200 if up else 503)
