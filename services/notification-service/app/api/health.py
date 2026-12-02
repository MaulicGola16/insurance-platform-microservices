"""GET /health → {status, checks: {postgres, rabbitmq, smtp}}. Only postgres is fatal for the API."""

import asyncio
from urllib.parse import urlparse

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

router = APIRouter(tags=["health"])


async def _tcp(host: str, port: int) -> str:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=1)
        writer.close()
        return "UP"
    except (OSError, TimeoutError):
        return "DOWN"


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    state = request.app.state
    s = state.settings
    try:
        async with state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        pg = "UP"
    except Exception:
        pg = "DOWN"
    amqp = urlparse(s.rabbitmq_url)
    checks = {
        "postgres": pg,
        "rabbitmq": await _tcp(amqp.hostname or "localhost", amqp.port or 5672),
        "smtp": await _tcp(s.smtp_host, s.smtp_port),
    }
    return JSONResponse({"status": pg, "checks": checks}, status_code=200 if pg == "UP" else 503)
