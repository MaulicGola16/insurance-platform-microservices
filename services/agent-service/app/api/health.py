"""GET /health → {status, checks: {postgres, llm}}. llm reports which model backend is configured."""

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    state = request.app.state
    checks: dict[str, Any] = {"llm": "AZURE_OPENAI" if state.settings.llm_enabled else "LOCAL_FALLBACK"}
    try:
        async with state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["postgres"] = "UP"
    except Exception:
        checks["postgres"] = "DOWN"
    up = checks["postgres"] == "UP"
    return JSONResponse({"status": "UP" if up else "DOWN", "checks": checks}, status_code=200 if up else 503)
