from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.api import assessments, claims, health, timeline
from app.core.config import Settings, get_settings
from app.core.security import JwtVerifier, require_admin
from app.services import guardrail_events
from app.services.assessment import AssessmentRunner, Assessor, build_assessor
from app.services.clients import KnowledgeClient, KycClient, PolicyClient
from app.services.guardrail_events import GuardrailLog
from app.services.object_store import ObjectStore, build_store, prepare


@dataclass
class Deps:
    """Optional pre-built dependencies (tests). Anything left None is created from settings."""

    engine: AsyncEngine | None = None
    store: ObjectStore | None = None
    http: httpx.AsyncClient | None = None  # policy-service, auth-service, rag-service
    assessor: Assessor | None = None
    verifier: Any = None
    background: bool = True  # False → assessments run inside the request (tests)


def create_app(settings: Settings, store: ObjectStore | None = None, deps: Deps | None = None) -> FastAPI:
    deps = deps or Deps(store=store)
    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    storage_http = httpx.AsyncClient(timeout=settings.storage_timeout_seconds)
    service_http = deps.http or httpx.AsyncClient(timeout=settings.service_http_timeout_seconds)
    ai_http = httpx.AsyncClient(timeout=settings.assessment_timeout_seconds)
    store = deps.store or store or build_store(
        storage_http,
        settings.document_storage_path,
        settings.azure_storage_account_name,
        settings.azure_storage_account_key,
        settings.azure_storage_container,
        settings.azure_storage_blob_endpoint,
    )
    policies = PolicyClient(
        service_http, settings.auth_base_url, settings.policy_service_url,
        settings.service_client_id, settings.service_client_secret,
    )
    glog = GuardrailLog(sessions, "claims-service")
    kyc = KycClient(service_http, settings.kyc_service_url, policies)
    runner = AssessmentRunner(
        sessions, store, policies, KnowledgeClient(service_http, settings.rag_service_url),
        deps.assessor or build_assessor(settings, ai_http),
        local_root=settings.document_storage_path, background=deps.background, guardrails=glog, kyc=kyc,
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
            if deps.http is None:
                await service_http.aclose()
            if deps.engine is None:
                await engine.dispose()

    app = FastAPI(title="claims-service", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.store = store
    app.state.policies = policies
    app.state.kyc = kyc
    app.state.assessments = runner
    app.state.guardrails = glog
    app.state.verifier = deps.verifier or JwtVerifier(settings.auth_jwks_url, settings.jwt_issuer, settings.jwt_audience)
    app.include_router(health.router)
    app.include_router(guardrail_events.build_router("/claims/guardrail-events", require_admin))
    app.include_router(claims.router)
    app.include_router(assessments.router)
    app.include_router(timeline.router)
    return app


def app_from_env() -> FastAPI:
    return create_app(get_settings())
