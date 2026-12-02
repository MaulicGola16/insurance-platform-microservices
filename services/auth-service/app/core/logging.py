"""Structured JSON logging + correlation-id middleware (pure ASGI). Never logs bodies or tokens."""

import logging
import re
import time
import uuid
from contextvars import ContextVar
from typing import Any

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

correlation_id_var: ContextVar[str] = ContextVar("correlation_id", default="")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
MAX_BODY_BYTES = 100 * 1024


def configure_logging(level: str) -> None:
    logging.basicConfig(level=level.upper(), format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", key="timestamp"),
            structlog.processors.dict_tracebacks,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level.upper())),
        cache_logger_on_first_use=True,
    )


class CorrelationIdMiddleware:
    """Reads/generates X-Correlation-Id, echoes it, rejects bodies > 100 kB, writes one access-log line."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.log = structlog.get_logger()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        incoming = headers.get("x-correlation-id", "")
        cid = incoming if _SAFE_ID.match(incoming) else str(uuid.uuid4())
        token = correlation_id_var.set(cid)
        structlog.contextvars.bind_contextvars(correlationId=cid)
        start = time.perf_counter()
        status: dict[str, Any] = {"code": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", [])
                message["headers"].append((b"x-correlation-id", cid.encode()))
            await send(message)

        try:
            length = headers.get("content-length", "")
            if length.isdigit() and int(length) > MAX_BODY_BYTES:
                await _too_large(cid, send_wrapper)
            else:
                await self.app(scope, receive, send_wrapper)
        finally:
            self.log.info(
                "request",
                service="auth-service",
                method=scope["method"],
                route=scope["path"],
                status=status["code"],
                durationMs=round((time.perf_counter() - start) * 1000, 1),
            )
            structlog.contextvars.clear_contextvars()
            correlation_id_var.reset(token)


async def _too_large(cid: str, send: Any) -> None:
    import json

    body = json.dumps(
        {"code": "PAYLOAD_TOO_LARGE", "message": "Request body too large", "correlationId": cid}
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})
