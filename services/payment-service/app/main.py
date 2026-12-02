"""App factory. Dependencies can be injected for tests; otherwise built from settings."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime

import httpx
import structlog
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.api import health, payments
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.core.security import JwksKeyResolver, JwtVerifier, KeyResolver
from app.events.messaging import RabbitRuntime, relay_once
from app.services.clients import PolicyClient, ServiceTokenProvider
from app.services.gateway import MockGateway, PaymentGateway
from app.services.payment_service import PaymentService, utcnow

log = structlog.get_logger()


@dataclass
class Deps:
    """Optional pre-built dependencies (tests). Anything left None is created from settings."""

    engine: AsyncEngine | None = None
    http: httpx.AsyncClient | None = None
    key_resolver: KeyResolver | None = None
    gateway: PaymentGateway | None = None
    clock: Callable[[], datetime] | None = None


async def _relay_loop(runtime: RabbitRuntime, engine: AsyncEngine, interval: float) -> None:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    while True:
        try:
            if runtime.publisher is not None:
                await relay_once(sessions, runtime.publisher, utcnow())
        except Exception as e:
            log.warning("outbox_relay_failed", error=type(e).__name__)
        await asyncio.sleep(interval)


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    deps = deps or Deps()
    configure_logging(settings.log_level)

    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    http = deps.http or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    resolver = deps.key_resolver or JwksKeyResolver(settings.auth_jwks_url, settings.http_timeout_seconds)
    tokens = ServiceTokenProvider(
        http, settings.auth_service_url, settings.service_client_id, settings.service_client_secret
    )
    policies = PolicyClient(http, settings.policy_service_url, tokens)
    svc = PaymentService(
        engine,
        policies,
        deps.gateway or MockGateway(),
        settings.gateway_timeout_seconds,
        **({"clock": deps.clock} if deps.clock else {}),
    )
    rabbit = RabbitRuntime(settings.rabbitmq_url) if settings.rabbitmq_url else None

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        relay: asyncio.Task[None] | None = None
        if rabbit is not None:
            await rabbit.start(svc.on_policy_cancelled)
            relay = asyncio.create_task(_relay_loop(rabbit, engine, settings.outbox_relay_interval_seconds))
        try:
            yield
        finally:
            if relay is not None:
                relay.cancel()
            if rabbit is not None:
                await rabbit.close()
            if deps.http is None:
                await http.aclose()
            if deps.engine is None:
                await engine.dispose()

    app = FastAPI(title="payment-service", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.rabbit = rabbit
    app.state.payment_service = svc
    app.state.verifier = JwtVerifier(resolver, settings.jwt_issuer, settings.jwt_audience)

    app.add_middleware(CorrelationIdMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(payments.router)
    return app


def app_from_env() -> FastAPI:
    """Uvicorn entrypoint: `uvicorn app.main:app_from_env --factory`."""
    return create_app()
