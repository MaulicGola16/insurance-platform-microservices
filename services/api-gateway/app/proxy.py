"""The gateway pipeline for every /api/** request.

Order is part of the security model: path guard → IP limits → authenticate → user/anon limits →
coarse RBAC → body limit → streaming proxy.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import structlog
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

from app.core import errors
from app.core.config import Settings
from app.core.errors import GatewayError, error_response
from app.core.routes import AI_CHAT_PATHS, UPLOAD_ROUTE, Route, check_path, find_route, is_public
from app.services.jwks import JwksVerifier, KeysUnavailable, TokenInvalid
from app.services.ratelimit import LimiterUnavailable, RateLimiter, RateResult, headers_for

log = structlog.get_logger()

HOP_BY_HOP = {
    b"connection",
    b"keep-alive",
    b"proxy-authenticate",
    b"proxy-authorization",
    b"te",
    b"trailer",
    b"trailers",
    b"transfer-encoding",
    b"upgrade",
    b"host",
}
STRIPPED_REQUEST = HOP_BY_HOP | {
    b"x-user-id",
    b"x-user-role",
    b"x-forwarded-for",
    b"x-forwarded-host",
    b"x-forwarded-proto",
}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class _BodyTooLarge(Exception):
    pass


@dataclass
class Gateway:
    settings: Settings
    http: httpx.AsyncClient
    verifier: JwksVerifier
    limiter: RateLimiter

    def client_ip(self, request: Request) -> str:
        if self.settings.trust_proxy:
            fwd = request.headers.get("x-forwarded-for")
            if fwd:
                return fwd.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    async def _limit(self, name: str, ident: str, limit: int, seen: list[RateResult]) -> None:
        try:
            result = await self.limiter.hit(name, ident, limit)
        except LimiterUnavailable as e:
            raise errors.unavailable("Rate limiter unavailable") from e
        seen.append(result)
        if not result.allowed:
            log.warning("rate_limited", limiter=name)
            raise GatewayError(
                429,
                "RATE_LIMITED",
                "Too many requests, slow down",
                headers={
                    "Retry-After": str(result.reset),
                    **{k.decode(): v.decode() for k, v in headers_for(result)},
                },
            )

    async def _authenticate(self, request: Request, route: Route, path: str) -> dict[str, str] | None:
        """BR-2..BR-5. Returns {sub, role} or None for anonymous access to a public route."""
        header = request.headers.get("authorization")
        public = is_public(route, request.method, path)
        if header is None:
            if public:
                return None
            raise errors.unauthenticated()
        if not header.startswith("Bearer "):
            raise errors.unauthenticated()
        try:
            claims = await self.verifier.verify(header[7:].strip())
        except TokenInvalid as e:
            raise errors.unauthenticated() from e
        except KeysUnavailable as e:
            log.warning("jwks.unavailable", error=str(e))
            raise errors.unavailable("Authentication keys unavailable") from e
        if claims["role"] == "SERVICE":  # service tokens are for internal calls only
            raise errors.unauthenticated()
        return {"sub": claims["sub"], "role": claims["role"]}

    async def handle(self, request: Request) -> Response:
        try:
            return await self._handle(request)
        except GatewayError as e:
            return error_response(e)

    async def _handle(self, request: Request) -> Response:
        s = self.settings
        raw_path = request.scope.get("raw_path", request.url.path.encode()).decode("latin-1").split("?", 1)[0]
        path = check_path(raw_path)
        route = find_route(path) if path else None
        if path is None or route is None:
            raise errors.not_found()
        request.state.upstream = route.upstream
        method = request.method
        ip = self.client_ip(request)
        seen: list[RateResult] = []

        await self._limit("global", f"ip:{ip}", s.rate_limit_global_per_min, seen)
        if method == "POST" and path in ("/api/auth/login", "/api/auth/signup"):
            await self._limit("auth", f"ip:{ip}", s.rate_limit_auth_per_min, seen)

        user = await self._authenticate(request, route, path)
        if user:
            request.state.user_id = user["sub"]
        if method == "POST" and path == "/api/quotes" and user is None:
            await self._limit("quote", f"ip:{ip}", s.rate_limit_anon_quote_per_min, seen)
        if method == "POST" and path == "/api/payments" and user is not None:
            await self._limit("payment", f"user:{user['sub']}", s.rate_limit_payment_per_min, seen)
        if method == "POST" and path in AI_CHAT_PATHS and user is not None:
            await self._limit("assistant", f"user:{user['sub']}", s.rate_limit_assistant_per_min, seen)

        if (
            route.write_role
            and method not in SAFE_METHODS
            and (user is None or user["role"] != route.write_role)
        ):
            raise errors.forbidden()

        limit = s.max_upload_bytes if method == "POST" and UPLOAD_ROUTE.match(path) else s.max_body_bytes
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            raise errors.payload_too_large()

        response = await self._forward(request, route, raw_path, user, ip, limit)
        if seen:
            tightest = min(seen, key=lambda r: r.remaining)
            response.raw_headers.extend(headers_for(tightest))
        return response

    async def _forward(
        self, request: Request, route: Route, raw_path: str, user: dict[str, str] | None, ip: str, limit: int
    ) -> Response:
        upstream = self.settings.upstreams[route.upstream]
        query = request.scope.get("query_string", b"").decode("latin-1")
        url = upstream + raw_path[len("/api") :] + (f"?{query}" if query else "")

        headers: list[tuple[bytes, bytes]] = [
            (k, v) for k, v in request.headers.raw if k.lower() not in STRIPPED_REQUEST
        ]
        if user:  # BR-5: identity only from the verified token
            headers += [(b"x-user-id", user["sub"].encode()), (b"x-user-role", user["role"].encode())]
        headers += [
            (b"x-forwarded-for", ip.encode()),
            (b"x-forwarded-proto", request.url.scheme.encode()),
            (b"x-forwarded-host", request.headers.get("host", "").encode()),
        ]

        has_body = "content-length" in request.headers or "transfer-encoding" in request.headers
        too_large = {"hit": False}

        async def body() -> AsyncIterator[bytes]:
            seen = 0
            async for chunk in request.stream():
                seen += len(chunk)
                if seen > limit:
                    too_large["hit"] = True
                    raise _BodyTooLarge
                yield chunk

        extra: dict[str, Any] = {}
        if route.slow:
            extra["timeout"] = httpx.Timeout(self.settings.ai_upstream_timeout_ms / 1000)
        upstream_req = self.http.build_request(
            request.method, url, headers=headers, content=body() if has_body else None, **extra
        )
        try:
            upstream_resp = await self.http.send(upstream_req, stream=True)
        except Exception as e:
            if too_large["hit"]:
                raise errors.payload_too_large() from e
            # could not even connect (refused, DNS, connect timeout — Windows retries refused SYNs) → 503;
            # connected but no response in time → 504 (BR-11)
            if isinstance(e, httpx.ConnectTimeout | httpx.PoolTimeout):
                log.warning("upstream.error", upstream=route.upstream, error=type(e).__name__)
                raise errors.unavailable() from e
            if isinstance(e, httpx.TimeoutException):
                log.warning("upstream.error", upstream=route.upstream, error="timeout")
                raise errors.timeout() from e
            if isinstance(e, httpx.TransportError):
                log.warning("upstream.error", upstream=route.upstream, error=type(e).__name__)
                raise errors.unavailable() from e
            raise

        response = StreamingResponse(
            upstream_resp.aiter_raw(),
            status_code=upstream_resp.status_code,
            background=BackgroundTask(upstream_resp.aclose),
        )
        response.raw_headers = [(k, v) for k, v in upstream_resp.headers.raw if k.lower() not in HOP_BY_HOP]
        return response


def health_payload(redis_status: str, jwks_up: bool, fail_open: bool) -> tuple[int, dict[str, Any]]:
    """GET /health → {status, checks: {redis, jwks}} (T-24). Redis DOWN is tolerated when failing open."""
    jwks = "UP" if jwks_up else "DOWN"
    healthy = jwks == "UP" and (redis_status != "DOWN" or fail_open)
    return (200 if healthy else 503), {
        "status": "UP" if healthy else "DOWN",
        "checks": {"redis": redis_status, "jwks": jwks},
    }
