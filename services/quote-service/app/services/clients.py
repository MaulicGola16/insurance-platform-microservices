"""Outbound HTTP clients (T-11, T-12).

2 s timeout, retries on GET, circuit breaker → 503 DEPENDENCY_UNAVAILABLE.
"""

import json
import time
from typing import Any

import httpx
import structlog
from redis.asyncio import Redis
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.core import errors
from app.core.logging import correlation_id_var

log = structlog.get_logger()


class CircuitBreaker:
    """Opens after `threshold` consecutive failures; half-opens after `reset_seconds`."""

    def __init__(self, threshold: int = 5, reset_seconds: float = 30.0) -> None:
        self.threshold = threshold
        self.reset_seconds = reset_seconds
        self.failures = 0
        self.opened_at: float | None = None

    def allow(self) -> bool:
        if self.opened_at is None:
            return True
        return time.monotonic() - self.opened_at >= self.reset_seconds  # half-open: let one try through

    def success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.monotonic()


class _Retryable(Exception):
    pass


async def _get_with_retries(
    http: httpx.AsyncClient, url: str, breaker: CircuitBreaker, name: str, headers: dict[str, str]
) -> httpx.Response:
    if not breaker.allow():
        raise errors.dependency_unavailable(name)
    headers = {**headers, "X-Correlation-Id": correlation_id_var.get()}
    try:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(3),  # 1 try + 2 retries
            wait=wait_exponential(multiplier=0.1, max=0.4),
            retry=retry_if_exception_type(_Retryable),
            reraise=True,
        ):
            with attempt:
                try:
                    resp = await http.get(url, headers=headers)
                except httpx.HTTPError as e:
                    raise _Retryable(str(e)) from e
                if resp.status_code >= 500:
                    raise _Retryable(f"{name} returned {resp.status_code}")
    except _Retryable as e:
        breaker.failure()
        log.warning("dependency_failed", dependency=name, error=str(e))
        raise errors.dependency_unavailable(name) from e
    breaker.success()
    return resp


class CatalogClient:
    """GET /catalog/plans/{planId}, cached in Redis `plan:{id}` (BR-1, BR-5)."""

    def __init__(self, http: httpx.AsyncClient, base_url: str, redis: Redis, cache_ttl: int) -> None:
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.redis = redis
        self.cache_ttl = cache_ttl
        self.breaker = CircuitBreaker()

    async def get_plan(self, plan_id: str) -> dict[str, Any]:
        key = f"plan:{plan_id}"
        cached = await self.redis.get(key) if self.cache_ttl else None
        if cached:
            plan_cached: dict[str, Any] = json.loads(cached)
            return plan_cached
        resp = await _get_with_retries(
            self.http, f"{self.base_url}/catalog/plans/{plan_id}", self.breaker, "catalog-service", {}
        )
        if resp.status_code == 404:
            raise errors.plan_not_available()
        if resp.status_code != 200:
            raise errors.dependency_unavailable("catalog-service")
        plan: dict[str, Any] = resp.json()
        if not plan.get("active", False):
            raise errors.plan_not_available()
        if self.cache_ttl:
            await self.redis.set(key, json.dumps(plan), ex=self.cache_ttl)
        return plan

    async def healthy(self) -> bool:
        try:
            resp = await self.http.get(f"{self.base_url}/health")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False


class AuthClient:
    """Assignment check (BR-9): auth-service answers GET /auth/users/{id} for an AGENT only if assigned."""

    def __init__(self, http: httpx.AsyncClient, base_url: str) -> None:
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.breaker = CircuitBreaker()

    async def is_assigned(self, customer_id: str, agent_token: str) -> bool:
        resp = await _get_with_retries(
            self.http,
            f"{self.base_url}/auth/users/{customer_id}",
            self.breaker,
            "auth-service",
            {"Authorization": f"Bearer {agent_token}"},
        )
        if resp.status_code == 200:
            return True
        if resp.status_code in (403, 404):
            return False
        raise errors.dependency_unavailable("auth-service")
