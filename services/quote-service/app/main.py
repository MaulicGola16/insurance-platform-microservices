"""App factory (T-03). Dependencies can be injected for tests; otherwise built from settings."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import structlog
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.api import health, internal, quotes
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.core.security import JwksKeyResolver, JwtVerifier, KeyResolver
from app.services.clients import AuthClient, CatalogClient
from app.services.quote_service import QuoteService
from app.services.quote_store import QuoteStore

log = structlog.get_logger()
HOUSEKEEPING_INTERVAL_SECONDS = 24 * 60 * 60


@dataclass
class Deps:
    """Optional pre-built dependencies (tests). Anything left None is created from settings."""

    engine: AsyncEngine | None = None
    redis: Redis | None = None
    http: httpx.AsyncClient | None = None
    key_resolver: KeyResolver | None = None
    clock: Any = None
    extra: dict[str, Any] = field(default_factory=dict)


async def _housekeeping(svc: QuoteService) -> None:
    while True:
        await asyncio.sleep(HOUSEKEEPING_INTERVAL_SECONDS)
        try:
            log.info("saved_quotes_expired", count=await svc.expire_saved())
        except Exception as e:
            log.warning("housekeeping_failed", error=type(e).__name__)


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    deps = deps or Deps()
    configure_logging(settings.log_level)

    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    redis = deps.redis or Redis.from_url(settings.redis_url, socket_timeout=2)
    http = deps.http or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    resolver = deps.key_resolver or JwksKeyResolver(settings.auth_jwks_url, settings.http_timeout_seconds)

    catalog = CatalogClient(http, settings.catalog_service_url, redis, settings.plan_cache_ttl_seconds)
    auth = AuthClient(http, settings.auth_service_url)
    store = QuoteStore(redis, engine)
    svc_kwargs: dict[str, Any] = {"clock": deps.clock} if deps.clock else {}
    quote_service = QuoteService(
        store, catalog, auth, settings.quote_ttl_seconds, settings.saved_quote_ttl_days, **svc_kwargs
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(_housekeeping(quote_service))
        try:
            yield
        finally:
            task.cancel()
            if deps.http is None:
                await http.aclose()
            if deps.redis is None:
                await redis.aclose()
            if deps.engine is None:
                await engine.dispose()

    app = FastAPI(title="quote-service", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.redis = redis
    app.state.catalog = catalog
    app.state.quote_service = quote_service
    app.state.verifier = JwtVerifier(resolver, settings.jwt_issuer, settings.jwt_audience)

    app.add_middleware(CorrelationIdMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(quotes.router)
    app.include_router(internal.router)
    return app


def app_from_env() -> FastAPI:
    """Uvicorn entrypoint: `uvicorn app.main:app_from_env --factory`."""
    return create_app()
