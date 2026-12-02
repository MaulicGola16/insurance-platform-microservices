"""GET /health → {status, checks: {postgres, rabbitmq}}."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    state = request.app.state
    checks: dict[str, str] = {}
    try:
        async with state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["postgres"] = "UP"
    except Exception:
        checks["postgres"] = "DOWN"
    rabbit = state.rabbit
    checks["rabbitmq"] = "DISABLED" if rabbit is None else ("UP" if rabbit.healthy else "DOWN")
    up = checks["postgres"] == "UP" and checks["rabbitmq"] != "DOWN"
    return JSONResponse({"status": "UP" if up else "DOWN", "checks": checks}, status_code=200 if up else 503)
