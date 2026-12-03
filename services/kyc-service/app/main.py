from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.api import health, kyc, underwriting
from app.core.config import Settings, get_settings
from app.core.security import JwtVerifier, require_admin
from app.services import guardrail_events
from app.services.guardrail_events import GuardrailLog
from app.services.object_store import ObjectStore, build_store, prepare
from app.services.verification import GuidelineClient, Reader, VerificationRunner, build_reader


@dataclass
class Deps:
    """Optional pre-built dependencies (tests). Anything left None is created from settings."""

    engine: AsyncEngine | None = None
    store: ObjectStore | None = None
    reader: Reader | None = None
    verifier: Any = None
    background: bool = True  # False -> verification runs inside the request (tests)
    rag_http: httpx.AsyncClient | None = None  # knowledge search (tests inject a mock)


def create_app(settings: Settings, deps: Deps | None = None) -> FastAPI:
    deps = deps or Deps()
    if not settings.kyc_id_pepper:
        raise RuntimeError("KYC_ID_PEPPER must be set")
    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    storage_http = httpx.AsyncClient(timeout=settings.storage_timeout_seconds)
    ai_http = httpx.AsyncClient(timeout=settings.verification_timeout_seconds)
    rag_http = deps.rag_http or httpx.AsyncClient(timeout=settings.service_http_timeout_seconds)
    store = deps.store or build_store(
        storage_http, settings.document_storage_path, settings.azure_storage_account_name,
        settings.azure_storage_account_key, settings.azure_storage_container, settings.azure_storage_blob_endpoint,
    )
    glog = GuardrailLog(sessions, "kyc-service")
    runner = VerificationRunner(
        sessions, store, deps.reader or build_reader(settings, ai_http), settings.kyc_id_pepper, glog,
        background=deps.background,
        guidance=GuidelineClient(rag_http, settings.rag_service_url),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await prepare(store)
        try:
            yield
        finally:
            await runner.close()
            await storage_http.aclose()
            await ai_http.aclose()
            if deps.rag_http is None:
                await rag_http.aclose()
            if deps.engine is None:
                await engine.dispose()

    app = FastAPI(title="kyc-service", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.store = store
    app.state.guardrails = glog
    app.state.verification = runner
    app.state.verifier = deps.verifier or JwtVerifier(
        settings.auth_jwks_url, settings.jwt_issuer, settings.jwt_audience
    )
    app.include_router(health.router)
    app.include_router(guardrail_events.build_router("/kyc/guardrail-events", require_admin))
    app.include_router(kyc.router)
    app.include_router(underwriting.router)
    return app


def app_from_env() -> FastAPI:
    return create_app(get_settings())
