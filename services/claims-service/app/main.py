from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import claims, health
from app.core.config import get_settings
from app.core.security import JwtVerifier


def app_from_env() -> FastAPI:
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    Path(settings.document_storage_path).mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="claims-service", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.verifier = JwtVerifier(settings.auth_jwks_url, settings.jwt_issuer, settings.jwt_audience)
    app.include_router(health.router)
    app.include_router(claims.router)
    return app
