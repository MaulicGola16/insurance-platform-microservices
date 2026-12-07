"""Recipient lookup (BR-3): auth-service `GET /internal/users/{id}`.

Uses a cached SERVICE token; results are cached for 5 minutes.
"""

import time
from dataclasses import dataclass

import httpx

from app.core.logging import correlation_id_var


class RecipientUnavailable(Exception):
    """Transient: auth-service down / unexpected status → message is retried, then dead-lettered."""


class RecipientNotFound(Exception):
    """Permanent: the user does not exist → message is dead-lettered."""


@dataclass(frozen=True)
class Recipient:
    user_id: str
    email: str
    phone: str | None
    full_name: str


class RecipientClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        base_url: str,
        client_id: str,
        client_secret: str,
        cache_seconds: float = 300,
    ) -> None:
        self.http = http
        self.base = base_url.rstrip("/")
        self.client_id, self.client_secret = client_id, client_secret
        self.cache_seconds = cache_seconds
        self._token: str | None = None
        self._token_exp = 0.0
        self._cache: dict[str, tuple[float, Recipient]] = {}

    async def _service_token(self) -> str:
        if self._token and time.monotonic() < self._token_exp - 30:
            return self._token
        try:
            resp = await self.http.post(
                f"{self.base}/internal/token",
                json={"clientId": self.client_id, "clientSecret": self.client_secret},
            )
        except httpx.HTTPError as e:
            raise RecipientUnavailable(f"token: {type(e).__name__}") from e
        if resp.status_code != 200:
            raise RecipientUnavailable(f"token: HTTP {resp.status_code}")
        body = resp.json()
        self._token = str(body["accessToken"])
        self._token_exp = time.monotonic() + float(body.get("expiresIn", 300))
        return self._token

    async def get(self, user_id: str) -> Recipient:
        hit = self._cache.get(user_id)
        if hit and time.monotonic() - hit[0] < self.cache_seconds:
            return hit[1]
        token = await self._service_token()
        try:
            resp = await self.http.get(
                f"{self.base}/internal/users/{user_id}",
                headers={"Authorization": f"Bearer {token}", "X-Correlation-Id": correlation_id_var.get()},
            )
        except httpx.HTTPError as e:
            raise RecipientUnavailable(f"lookup: {type(e).__name__}") from e
        if resp.status_code == 404:
            raise RecipientNotFound(user_id)
        if resp.status_code == 401:
            self._token = None  # token may have expired early; retry later
            raise RecipientUnavailable("lookup: HTTP 401")
        if resp.status_code != 200:
            raise RecipientUnavailable(f"lookup: HTTP {resp.status_code}")
        u = resp.json()
        r = Recipient(
            user_id=user_id, email=u["email"], phone=u.get("phone"), full_name=u.get("fullName") or ""
        )
        self._cache[user_id] = (time.monotonic(), r)
        return r
