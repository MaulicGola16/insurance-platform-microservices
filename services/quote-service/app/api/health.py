"""GET /health → {status, checks: {postgres, redis, catalog}} (T-33). Catalog is non-fatal."""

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
    try:
        await state.redis.ping()
        checks["redis"] = "UP"
    except Exception:
        checks["redis"] = "DOWN"
    checks["catalog"] = "UP" if await state.catalog.healthy() else "DEGRADED"
    up = checks["postgres"] == "UP" and checks["redis"] == "UP"
    return JSONResponse({"status": "UP" if up else "DOWN", "checks": checks}, status_code=200 if up else 503)
