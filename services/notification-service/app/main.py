"""App factory. Dependencies can be injected for tests; otherwise built from settings."""

import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.api import health, notifications
from app.channels.senders import ConsoleSmsSender, Sender, SmtpEmailSender
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.core.security import JwksKeyResolver, JwtVerifier, KeyResolver
from app.services.notifier import Notifier
from app.services.recipients import RecipientClient


@dataclass
class Deps:
    engine: AsyncEngine | None = None
    http: httpx.AsyncClient | None = None
    key_resolver: KeyResolver | None = None
    email: Sender | None = None
    sms: Sender | None = None
    clock: Any = None


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    deps = deps or Deps()
    configure_logging(settings.log_level)

    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    http = deps.http or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    resolver = deps.key_resolver or JwksKeyResolver(settings.auth_jwks_url, settings.http_timeout_seconds)
    kwargs: dict[str, Any] = {"clock": deps.clock} if deps.clock else {}
    notifier = Notifier(
        engine,
        RecipientClient(
            http, settings.auth_service_url, settings.service_client_id, settings.service_client_secret
        ),
        deps.email or SmtpEmailSender(settings.smtp_host, settings.smtp_port, settings.mail_from),
        deps.sms or ConsoleSmsSender(),
        max_attempts=settings.max_attempts,
        backoff=settings.send_backoff_seconds,
        **kwargs,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await notifier.ensure_default_templates()
        try:
            yield
        finally:
            if deps.http is None:
                await http.aclose()
            if deps.engine is None:
                await engine.dispose()

    app = FastAPI(
        title="notification-service", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.notifier = notifier
    app.state.verifier = JwtVerifier(resolver, settings.jwt_issuer, settings.jwt_audience)
    app.add_middleware(CorrelationIdMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(notifications.router)
    return app


def app_from_env() -> FastAPI:
    """Uvicorn entrypoint: `uvicorn app.main:app_from_env --factory`."""
    return create_app()
