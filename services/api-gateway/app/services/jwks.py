"""RS256 verification against auth-service JWKS (BR-3, BR-13).

Keys are cached for `cache_ms`; an unknown `kid` triggers one refetch, at most once per `cooldown_ms`.
If keys cannot be fetched and none is cached → KeysUnavailable (→ 503), not a 401.
"""

import asyncio
import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt


class KeysUnavailable(Exception):
    pass


class TokenInvalid(Exception):
    pass


class JwksVerifier:
    def __init__(
        self,
        http: httpx.AsyncClient,
        url: str,
        issuer: str,
        audience: str,
        cache_ms: int,
        cooldown_ms: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.http = http
        self.url = url
        self.issuer = issuer
        self.audience = audience
        self.cache_s = cache_ms / 1000
        self.cooldown_s = cooldown_ms / 1000
        self.clock = clock
        self.keys: dict[str, Any] = {}
        self.fetched_at: float | None = None
        self.last_attempt: float | None = None
        self.ready = False
        self._lock = asyncio.Lock()

    async def _fetch(self) -> None:
        self.last_attempt = self.clock()
        try:
            resp = await self.http.get(self.url, timeout=3.0)
            if resp.status_code != 200:
                raise KeysUnavailable(f"JWKS returned {resp.status_code}")
            keys = {}
            for jwk in resp.json()["keys"]:
                if jwk.get("kty") == "RSA" and isinstance(jwk.get("kid"), str):
                    keys[jwk["kid"]] = jwt.PyJWK(jwk, algorithm="RS256").key
        except (httpx.HTTPError, ValueError, KeyError, TypeError, jwt.PyJWTError) as e:
            raise KeysUnavailable(str(e)) from e
        self.keys = keys
        self.fetched_at = self.clock()

    async def _key(self, kid: str) -> Any:
        async with self._lock:
            now = self.clock()
            if self.fetched_at is None or now - self.fetched_at > self.cache_s:
                try:
                    await self._fetch()
                except KeysUnavailable:
                    if kid not in self.keys:  # serve from a stale cache if we can
                        raise
            if kid in self.keys:
                return self.keys[kid]
            if self.last_attempt is None or self.clock() - self.last_attempt >= self.cooldown_s:
                await self._fetch()  # unknown kid → one refetch (key rotation)
            if kid in self.keys:
                return self.keys[kid]
            raise TokenInvalid("unknown kid")

    async def verify(self, token: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as e:
            raise TokenInvalid("malformed token") from e
        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str):
            raise TokenInvalid("unsupported header")
        key = await self._key(kid)
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.audience,
                leeway=30,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except jwt.PyJWTError as e:
            raise TokenInvalid(str(e)) from e
        if not isinstance(claims.get("sub"), str) or not isinstance(claims.get("role"), str):
            raise TokenInvalid("missing sub/role")
        self.ready = True
        return claims

    async def check_ready(self) -> bool:
        """For /health: fetch JWKS once if no key has been resolved yet."""
        if self.ready or self.keys:
            return True
        try:
            async with self._lock:
                await self._fetch()
        except KeysUnavailable:
            return False
        return True
