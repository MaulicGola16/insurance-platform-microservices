"""App factory. Dependencies can be injected for tests; otherwise built from settings."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import structlog
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.api.routes import router
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.keys import KeyMaterial
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.services.auth_service import AuthService
from app.services.tokens import Passwords, Tokens

log = structlog.get_logger()
PURGE_INTERVAL_SECONDS = 24 * 60 * 60


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class Deps:
    """Optional pre-built dependencies (tests). Anything left None is created from settings."""

    engine: AsyncEngine | None = None
    keys: KeyMaterial | None = None
    clock: Callable[[], datetime] | None = None


async def _purge_loop(svc: AuthService) -> None:
    while True:
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)
        try:
            await svc.purge_expired_tokens()
        except Exception as e:
            log.warning("purge_failed", error=type(e).__name__)


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    deps = deps or Deps()
    configure_logging(settings.log_level)

    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    keys = deps.keys or KeyMaterial.from_file(settings.jwt_private_key_path, settings.jwt_key_id)
    clock = deps.clock or utcnow
    tokens = Tokens(settings, keys, clock)
    auth_service = AuthService(engine, settings, tokens, Passwords(settings.bcrypt_cost), clock)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await auth_service.ensure_admin()
        if settings.seed_on_start:
            from app.seed import seed_demo_users

            await seed_demo_users(auth_service)
        task = asyncio.create_task(_purge_loop(auth_service))
        try:
            yield
        finally:
            task.cancel()
            if deps.engine is None:
                await engine.dispose()

    app = FastAPI(title="auth-service", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.keys = keys
    app.state.tokens = tokens
    app.state.auth_service = auth_service

    app.add_middleware(CorrelationIdMiddleware)
    register_error_handlers(app)
    app.include_router(router)
    return app


def app_from_env() -> FastAPI:
    """Uvicorn entrypoint: `uvicorn app.main:app_from_env --factory`."""
    return create_app()
