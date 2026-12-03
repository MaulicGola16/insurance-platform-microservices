"""App factory. Dependencies can be injected for tests; otherwise built from settings."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.api import routes
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.core.security import JwksKeyResolver, JwtVerifier, KeyResolver
from app.events.bus import EventPublisher, relay_once
from app.events.rabbit import RabbitBus
from app.services.clients import Clients
from app.services.documents import DocumentStore
from app.services.lifecycle import LifecycleService
from app.services.object_store import ObjectStore, build_store, prepare
from app.services.policy_service import PolicyService

log = structlog.get_logger()


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class Deps:
    """Optional pre-built dependencies (tests). Anything left None is created from settings."""

    engine: AsyncEngine | None = None
    http: httpx.AsyncClient | None = None
    key_resolver: KeyResolver | None = None
    clock: Callable[[], datetime] | None = None
    publisher: EventPublisher | None = None
    store: ObjectStore | None = None


async def _every(seconds: float, name: str, job: Callable[[], Awaitable[Any]]) -> None:
    while True:
        try:
            await job()
        except Exception as e:  # keep the loop alive; the next tick retries
            log.warning("job_failed", job=name, error=type(e).__name__)
        await asyncio.sleep(seconds)


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    deps = deps or Deps()
    configure_logging(settings.log_level)
    clock = deps.clock or utcnow

    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    http = deps.http or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    resolver = deps.key_resolver or JwksKeyResolver(settings.auth_jwks_url, settings.http_timeout_seconds)
    storage_http = httpx.AsyncClient(timeout=settings.storage_timeout_seconds)
    store = deps.store or build_store(
        storage_http,
        settings.documents_dir,
        settings.azure_storage_account_name,
        settings.azure_storage_account_key,
        settings.azure_storage_container,
        settings.azure_storage_blob_endpoint,
    )
    documents = DocumentStore(store)
    clients = Clients(
        http,
        settings.auth_service_url,
        settings.quote_service_url,
        settings.service_client_id,
        settings.service_client_secret,
        settings.kyc_service_url,
    )
    policy_service = PolicyService(
        sessions, clients, documents, settings.unpaid_timeout_hours, settings.grace_days, clock
    )
    lifecycle = LifecycleService(sessions, documents, settings.grace_days, clock)
    bus = RabbitBus(settings.rabbitmq_url) if settings.rabbitmq_url and deps.publisher is None else None
    publisher: EventPublisher | None = deps.publisher or bus

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        tasks: list[asyncio.Task[None]] = []
        await prepare(store)
        if settings.seed_on_start:
            from app.seed import seed

            log.info("seeded_policies", inserted=await seed(sessions, clock))
        if bus is not None:
            await bus.connect()
            await bus.consume(lifecycle.handle)
        if publisher is not None and deps.publisher is None:
            tasks.append(
                asyncio.create_task(
                    _every(
                        settings.relay_interval_seconds,
                        "outbox_relay",
                        lambda: relay_once(sessions, publisher, clock),
                    )
                )
            )
        if deps.engine is None:  # background schedulers only in a real deployment
            tasks.append(
                asyncio.create_task(_every(settings.sweep_interval_seconds, "unpaid_and_pdf", _sweep))
            )
            tasks.append(asyncio.create_task(_every(settings.daily_jobs_interval_seconds, "daily", _daily)))
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
            if bus is not None:
                await bus.close()
            if deps.http is None:
                await http.aclose()
            await storage_http.aclose()
            if deps.engine is None:
                await engine.dispose()

    async def _sweep() -> None:
        await lifecycle.cancel_unpaid()
        await lifecycle.generate_missing_documents()

    async def _daily() -> None:
        await lifecycle.send_renewal_reminders()
        await lifecycle.expire_policies()

    app = FastAPI(title="policy-service", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessions = sessions
    app.state.bus = bus
    app.state.store = store
    app.state.publisher = publisher
    app.state.policy_service = policy_service
    app.state.lifecycle = lifecycle
    app.state.verifier = JwtVerifier(resolver, settings.jwt_issuer, settings.jwt_audience)

    app.add_middleware(CorrelationIdMiddleware)
    register_error_handlers(app)
    app.include_router(routes.router)
    return app


def app_from_env() -> FastAPI:
    """Uvicorn entrypoint: `uvicorn app.main:app_from_env --factory`."""
    return create_app()
