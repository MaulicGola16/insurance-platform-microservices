"""App factory. Dependencies can be injected for tests; otherwise built from settings."""

import contextlib
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime

import structlog
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api import catalog
from app.core.config import Settings, get_settings
from app.core.errors import error_body, register_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.core.security import JwksKeyResolver, JwtVerifier, KeyResolver
from app.services.catalog_service import CatalogService, utcnow
from app.services.seeding import seed_catalog

log = structlog.get_logger()


@dataclass
class Deps:
    engine: AsyncEngine | None = None
    key_resolver: KeyResolver | None = None
    clock: Callable[[], datetime] | None = None


class BodyLimitMiddleware:
    """Rejects bodies over the limit (256 kB) by Content-Length before they are read."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            length = dict(scope.get("headers", [])).get(b"content-length")
            if length is not None and length.isdigit() and int(length) > self.max_bytes:
                body = json.dumps(error_body("PAYLOAD_TOO_LARGE", "Request body too large")).encode()
                await send(
                    {
                        "type": "http.response.start",
                        "status": 413,
                        "headers": [(b"content-type", b"application/json")],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    deps = deps or Deps()
    configure_logging(settings.log_level)
    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    resolver = deps.key_resolver or JwksKeyResolver(settings.auth_jwks_url, settings.jwks_timeout_seconds)
    svc = CatalogService(engine, settings.default_tax_rate, deps.clock or utcnow)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if settings.seed_on_start:
            log.info("catalog.seeded", inserted=await seed_catalog(engine))
        try:
            yield
        finally:
            if deps.engine is None:
                await engine.dispose()

    app = FastAPI(title="catalog-service", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.catalog_service = svc
    app.state.verifier = JwtVerifier(resolver, settings.jwt_issuer, settings.jwt_audience)

    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(CorrelationIdMiddleware)
    register_error_handlers(app)

    @app.get("/health")
    async def health(request: Request) -> JSONResponse:
        try:
            async with request.app.state.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            status = "UP"
        except Exception:
            status = "DOWN"
        return JSONResponse(
            {"status": status, "checks": {"postgres": status}}, status_code=200 if status == "UP" else 503
        )

    app.include_router(catalog.router)
    return app


def app_from_env() -> FastAPI:
    """Uvicorn entrypoint: `uvicorn app.main:app_from_env --factory`."""
    return create_app()
