"""App factory. Dependencies can be injected for tests; otherwise built from settings."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
from redis.asyncio import Redis
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from app.core.config import Settings, get_settings
from app.core.cors import CorsMiddleware
from app.core.errors import error_response, not_found
from app.core.logging import EdgeMiddleware, configure_logging
from app.proxy import Gateway, health_payload
from app.services.jwks import JwksVerifier
from app.services.ratelimit import RateLimiter

ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
_UNSET: Any = object()


def make_redis(settings: Settings, deps: "Deps") -> Any:
    if deps.redis is not _UNSET:
        return deps.redis
    if settings.redis_url:
        return Redis.from_url(settings.redis_url, socket_timeout=1, socket_connect_timeout=2)
    return None


async def redis_status(redis: Any) -> str:
    if redis is None:
        return "DISABLED"
    try:
        await asyncio.wait_for(redis.ping(), timeout=1)
        return "UP"
    except Exception:
        return "DOWN"


@dataclass
class Deps:
    """Optional pre-built dependencies (tests). `redis=None` forces in-memory rate limits."""

    http: httpx.AsyncClient | None = None
    redis: Any = _UNSET


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> Starlette:
    settings = settings or get_settings()
    deps = deps or Deps()
    configure_logging(settings.log_level)

    timeout = settings.upstream_timeout_ms / 1000
    http = deps.http or httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
        follow_redirects=False,
    )
    redis = make_redis(settings, deps)

    verifier = JwksVerifier(
        http,
        settings.auth_jwks_url,
        settings.jwt_issuer,
        settings.jwt_audience,
        settings.jwks_cache_ms,
        settings.jwks_cooldown_ms,
    )
    gateway = Gateway(settings, http, verifier, RateLimiter(redis, settings.rate_limit_fail_open))

    async def health(_request: Request) -> Response:
        redis_state = await redis_status(redis)
        status, body = health_payload(
            redis_state, await verifier.check_ready(), settings.rate_limit_fail_open
        )
        return JSONResponse(body, status_code=status)

    async def api(request: Request) -> Response:
        return await gateway.handle(request)

    def root(_request: Request) -> Response:
        return RedirectResponse(url="http://127.0.0.1:5173/", status_code=307)

    def unknown(_request: Request) -> Response:
        return error_response(not_found())

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if deps.http is None:
                await http.aclose()
            if deps.redis is _UNSET and redis is not None:
                await redis.aclose()

    app = Starlette(
        routes=[
            Route("/", root, methods=["GET"]),
            Route("/health", health, methods=["GET"]),
            Route("/api", api, methods=ALL_METHODS),
            Route("/api/{rest:path}", api, methods=ALL_METHODS),
            Route("/{rest:path}", unknown, methods=ALL_METHODS),
        ],
        lifespan=lifespan,
    )
    app.state.gateway = gateway
    # outermost first: correlation id + security headers wrap CORS, which wraps routing
    app.add_middleware(CorsMiddleware, origins=settings.cors_origin_list)
    app.add_middleware(EdgeMiddleware)
    return app


def app_from_env() -> Starlette:
    """Uvicorn entrypoint: `uvicorn app.main:app_from_env --factory`."""
    return create_app()
