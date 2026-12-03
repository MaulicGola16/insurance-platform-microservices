"""App factory. Dependencies can be injected for tests; otherwise built from settings."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import structlog
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.api import health, knowledge
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.core.security import JwksKeyResolver, JwtVerifier, KeyResolver, require_admin
from app.services import guardrail_events
from app.services.knowledge_service import KnowledgeService
from app.services.llm import Answerer, Embedder, build_models
from app.services.object_store import ObjectStore, build_store, prepare

log = structlog.get_logger()


@dataclass
class Deps:
    """Optional pre-built dependencies (tests). Anything left None is created from settings."""

    engine: AsyncEngine | None = None
    http: httpx.AsyncClient | None = None
    key_resolver: KeyResolver | None = None
    embedder: Embedder | None = None
    answerer: Answerer | None = None
    store: ObjectStore | None = None


async def _seed_in_background(svc: KnowledgeService) -> None:
    from app.seed import seed  # local import: seed imports this module's dependencies

    try:
        result = await seed(svc)
        log.info("seed.done", **result)
    except Exception as e:
        log.warning("seed.failed", error=type(e).__name__)


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    deps = deps or Deps()
    configure_logging(settings.log_level)

    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    http = deps.http or httpx.AsyncClient(timeout=settings.llm_timeout_seconds)
    resolver = deps.key_resolver or JwksKeyResolver(settings.auth_jwks_url, 2.0)
    embedder, answerer = build_models(settings, http)
    storage_http = httpx.AsyncClient(timeout=settings.storage_timeout_seconds)
    store = deps.store or build_store(
        storage_http,
        settings.document_storage_path,
        settings.azure_storage_account_name,
        settings.azure_storage_account_key,
        settings.azure_storage_container,
        settings.azure_storage_blob_endpoint,
    )
    knowledge_service = KnowledgeService(
        engine,
        deps.embedder or embedder,
        deps.answerer or answerer,
        settings.min_score,
        settings.rag_top_k,
        store,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await prepare(store)
        task = asyncio.create_task(_seed_in_background(knowledge_service)) if settings.seed_on_start else None
        try:
            yield
        finally:
            if task:
                task.cancel()
            if deps.http is None:
                await http.aclose()
            await storage_http.aclose()
            if deps.engine is None:
                await engine.dispose()

    app = FastAPI(title="rag-service", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.knowledge = knowledge_service
    app.state.guardrails = knowledge_service.guardrails
    app.state.store = store
    app.state.verifier = JwtVerifier(resolver, settings.jwt_issuer, settings.jwt_audience)

    app.add_middleware(CorrelationIdMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(guardrail_events.build_router("/knowledge/guardrail-events", require_admin))
    app.include_router(knowledge.router)
    log.info("storage.mode", backend=store.backend)
    log.info("llm.mode", mode="AZURE_OPENAI" if settings.use_azure else "LOCAL_FALLBACK")
    return app


def app_from_env() -> FastAPI:
    """Uvicorn entrypoint: `uvicorn app.main:app_from_env --factory`."""
    return create_app()
