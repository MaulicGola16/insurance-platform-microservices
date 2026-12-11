"""App factory. Dependencies can be injected for tests; otherwise built from settings."""

import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime

import httpx
import structlog
from fastapi import FastAPI
from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.api import assistant, health
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.core.security import JwksKeyResolver, JwtVerifier, KeyResolver, require_admin
from app.services import guardrail_events
from app.services.agent import AssistantService
from app.services.chatbot.engine import ChatEngine
from app.services.graph.checkpoint import SqlAlchemyCheckpointSaver
from app.services.graph.routing import LlmRouter, Router, keyword_router
from app.services.guardrail_events import GuardrailLog
from app.services.lc_models import build_chat_model, model_label
from app.services.llm import AzureOpenAIChat, ChatModel, LocalChatModel
from app.services.memory_store import MemoryStore
from app.services.recommender import Catalogue, Recommender
from app.services.store import Store
from app.services.tools import ToolRunner

log = structlog.get_logger()


@dataclass
class Deps:
    """Optional pre-built dependencies (tests). Anything left None is created from settings."""

    engine: AsyncEngine | None = None
    http: httpx.AsyncClient | None = None
    llm_http: httpx.AsyncClient | None = None
    model: ChatModel | None = None  # protocol model: policy finder + offline graph model
    chat_model: BaseChatModel | None = None  # LangChain model for the graph (ADR-0013)
    router: Router | None = None
    key_resolver: KeyResolver | None = None
    clock: Callable[[], datetime] | None = None


def build_model(settings: Settings, http: httpx.AsyncClient) -> ChatModel:
    if not settings.llm_enabled:
        return LocalChatModel()
    return AzureOpenAIChat(
        http,
        settings.azure_openai_endpoint,
        settings.azure_openai_api_key,
        settings.azure_openai_chat_deployment,
        timeout=settings.llm_timeout_seconds,
        max_completion_tokens=settings.llm_max_completion_tokens,
    )


def _offline(settings: Settings) -> Settings:
    return settings.model_copy(update={"azure_openai_endpoint": ""})


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    deps = deps or Deps()
    configure_logging(settings.log_level)

    engine = deps.engine or create_async_engine(settings.database_url, pool_pre_ping=True)
    http = deps.http or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    llm_http = deps.llm_http or http
    resolver = deps.key_resolver or JwksKeyResolver(settings.auth_jwks_url, settings.http_timeout_seconds)
    model = deps.model or build_model(settings, llm_http)
    # an injected protocol model (tests) also drives the graph; else Azure ChatOpenAI or the local fallback
    chat_model = deps.chat_model or build_chat_model(
        settings if deps.model is None else _offline(settings), model
    )
    router = deps.router or (
        LlmRouter(chat_model) if settings.llm_enabled and deps.model is None else keyword_router
    )

    glog = GuardrailLog(async_sessionmaker(engine, expire_on_commit=False), "agent-service")
    kwargs = {"clock": deps.clock} if deps.clock else {}
    tools = ToolRunner(http, settings)
    service = AssistantService(
        Store(engine),
        chat_model,
        tools,
        SqlAlchemyCheckpointSaver(engine),
        router=router,
        max_steps=settings.agent_max_steps,
        history_turns=settings.conversation_history_turns,
        recursion_limit=settings.graph_recursion_limit,
        checkpoint_ttl_days=settings.graph_checkpoint_ttl_days,
        guardrails=glog,
        memory=MemoryStore(engine),
        engine=ChatEngine(tools, settings.engine_confidence_threshold) if settings.engine_enabled else None,
        memory_retention_days=settings.memory_retention_days,
        episodes_recalled=settings.memory_episodes_recalled,
        **kwargs,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        log.info(
            "startup",
            llm="AZURE_OPENAI" if settings.llm_enabled else "LOCAL_FALLBACK",
            model=model_label(chat_model),
        )
        try:
            yield
        finally:
            if deps.http is None:
                await http.aclose()
            if deps.engine is None:
                await engine.dispose()

    app = FastAPI(title="agent-service", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.assistant = service
    app.state.guardrails = glog
    app.state.recommender = Recommender(
        Catalogue(http, settings.catalog_service_url, settings.http_timeout_seconds),
        model,
        http,
        settings.kyc_service_url,
        settings.http_timeout_seconds,
        glog,
    )
    app.state.verifier = JwtVerifier(resolver, settings.jwt_issuer, settings.jwt_audience)

    app.add_middleware(CorrelationIdMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(guardrail_events.build_router("/assistant/guardrail-events", require_admin))
    app.include_router(assistant.router)
    return app


def app_from_env() -> FastAPI:
    """Uvicorn entrypoint: `uvicorn app.main:app_from_env --factory`."""
    return create_app()
