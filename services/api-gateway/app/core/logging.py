"""JSON logging, correlation ids (BR-9) and security headers — pure ASGI so streaming is unaffected."""

import logging
import re
import time
import uuid
from contextvars import ContextVar
from typing import Any

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

correlation_id_var: ContextVar[str] = ContextVar("correlation_id", default="")
CORRELATION_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")

# helmet-equivalent defaults for an API that serves JSON only
SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"referrer-policy", b"no-referrer"),
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"x-dns-prefetch-control", b"off"),
    (b"x-permitted-cross-domain-policies", b"none"),
    (b"origin-agent-cluster", b"?1"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"),
)


def configure_logging(level: str) -> None:
    lvl = level.upper()
    logging.basicConfig(level=lvl, format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", key="timestamp"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(lvl)),
        cache_logger_on_first_use=False,
    )


class EdgeMiddleware:
    """Correlation id in/out, security headers on every response, one access-log line per request.

    Never logs bodies, query strings or credentials (T-17).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.log = structlog.get_logger()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = ""
        headers: list[tuple[bytes, bytes]] = []
        for k, v in scope.get("headers", []):
            if k == b"x-correlation-id":
                incoming = v.decode("latin-1")
            else:
                headers.append((k, v))
        cid = incoming if CORRELATION_ID.match(incoming) else str(uuid.uuid4())
        headers.append((b"x-correlation-id", cid.encode()))  # forwarded upstream as-is
        scope = {**scope, "headers": headers}
        scope.setdefault("state", {})
        token = correlation_id_var.set(cid)
        start = time.perf_counter()
        status: dict[str, Any] = {"code": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                drop = (b"x-powered-by", b"x-correlation-id", b"server")
                raw = [(k, v) for k, v in message.get("headers", []) if k.lower() not in drop]
                present = {k.lower() for k, _ in raw}
                raw.extend(h for h in SECURITY_HEADERS if h[0] not in present)
                raw.append((b"x-correlation-id", cid.encode()))
                message = {**message, "headers": raw}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            state = scope.get("state", {})
            self.log.info(
                "request",
                service="api-gateway",
                correlationId=cid,
                method=scope["method"],
                path=scope["path"],
                status=status["code"],
                durationMs=round((time.perf_counter() - start) * 1000, 1),
                userId=state.get("user_id"),
                upstream=state.get("upstream"),
            )
            correlation_id_var.reset(token)
