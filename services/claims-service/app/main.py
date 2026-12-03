from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import claims, health
from app.core.config import Settings, get_settings
from app.core.security import JwtVerifier
from app.services.object_store import ObjectStore, build_store, prepare


def create_app(settings: Settings, store: ObjectStore | None = None) -> FastAPI:
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    storage_http = httpx.AsyncClient(timeout=settings.storage_timeout_seconds)
    store = store or build_store(
        storage_http,
        settings.document_storage_path,
        settings.azure_storage_account_name,
        settings.azure_storage_account_key,
        settings.azure_storage_container,
        settings.azure_storage_blob_endpoint,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await prepare(store)
        try:
            yield
        finally:
            await storage_http.aclose()
            await engine.dispose()

    app = FastAPI(title="claims-service", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.store = store
    app.state.verifier = JwtVerifier(settings.auth_jwks_url, settings.jwt_issuer, settings.jwt_audience)
    app.include_router(health.router)
    app.include_router(claims.router)
    return app


def app_from_env() -> FastAPI:
    return create_app(get_settings())
