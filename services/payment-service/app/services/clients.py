"""Outbound calls (BR-1).

SERVICE token from auth-service and authoritative policy data from policy-service.
"""

import time
from typing import Any

import httpx
import structlog
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.core import errors
from app.core.logging import correlation_id_var

log = structlog.get_logger()


class _Retryable(Exception):
    pass


async def _request(
    http: httpx.AsyncClient, method: str, url: str, name: str, **kwargs: Any
) -> httpx.Response:
    """1 try + 2 retries with backoff on transport errors and 5xx."""
    headers = {**kwargs.pop("headers", {}), "X-Correlation-Id": correlation_id_var.get()}
    try:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=0.1, max=0.4),
            retry=retry_if_exception_type(_Retryable),
            reraise=True,
        ):
            with attempt:
                try:
                    resp = await http.request(method, url, headers=headers, **kwargs)
                except httpx.HTTPError as e:
                    raise _Retryable(str(e)) from e
                if resp.status_code >= 500:
                    raise _Retryable(f"{name} returned {resp.status_code}")
    except _Retryable as e:
        log.warning("dependency_failed", dependency=name, error=str(e))
        raise errors.dependency_unavailable(name) from e
    return resp


class ServiceTokenProvider:
    """Client-credentials SERVICE token, cached until 30 s before expiry."""

    def __init__(self, http: httpx.AsyncClient, auth_url: str, client_id: str, client_secret: str) -> None:
        self.http = http
        self.url = auth_url.rstrip("/") + "/internal/token"
        self.client_id = client_id
        self.client_secret = client_secret
        self._token: str | None = None
        self._expires_at = 0.0

    async def token(self) -> str:
        if self._token and time.monotonic() < self._expires_at - 30:
            return self._token
        resp = await _request(
            self.http,
            "POST",
            self.url,
            "auth-service",
            json={"clientId": self.client_id, "clientSecret": self.client_secret},
        )
        if resp.status_code != 200:
            log.error("service_token_rejected", status=resp.status_code)
            raise errors.dependency_unavailable("auth-service")
        body = resp.json()
        self._token = str(body["accessToken"])
        self._expires_at = time.monotonic() + float(body.get("expiresIn", 300))
        return self._token


class PolicyClient:
    def __init__(self, http: httpx.AsyncClient, base_url: str, tokens: ServiceTokenProvider) -> None:
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.tokens = tokens

    async def get_policy(self, policy_id: str) -> dict[str, Any]:
        token = await self.tokens.token()
        resp = await _request(
            self.http,
            "GET",
            f"{self.base_url}/internal/policies/{policy_id}",
            "policy-service",
            headers={"Authorization": f"Bearer {token}"},
        )
        if resp.status_code == 404:
            raise errors.policy_not_found()
        if resp.status_code != 200:
            raise errors.dependency_unavailable("policy-service")
        policy: dict[str, Any] = resp.json()
        return policy
