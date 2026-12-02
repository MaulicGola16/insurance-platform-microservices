"""JWT verification against auth-service JWKS (RS256, iss, aud, exp). Defence in depth behind the gateway:
identity always comes from a verified token, never from X-User-* headers."""

import asyncio
from dataclasses import dataclass
from typing import Any, Protocol

import jwt
from fastapi import Request

from app.core import errors


@dataclass(frozen=True)
class Principal:
    sub: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "ADMIN"


class KeyResolver(Protocol):
    def key_for(self, token: str) -> Any: ...


class JwksKeyResolver:
    """PyJWKClient caches the key set; cached keys keep working during a JWKS outage."""

    def __init__(self, url: str, timeout: float) -> None:
        self._client = jwt.PyJWKClient(url, cache_keys=True, lifespan=600, timeout=int(max(timeout, 1)))

    def key_for(self, token: str) -> Any:
        return self._client.get_signing_key_from_jwt(token).key


class JwtVerifier:
    def __init__(self, resolver: KeyResolver, issuer: str, audience: str) -> None:
        self.resolver = resolver
        self.issuer = issuer
        self.audience = audience

    async def verify(self, token: str) -> Principal:
        try:
            key = await asyncio.to_thread(self.resolver.key_for, token)  # blocking I/O on cache miss
        except jwt.PyJWKClientConnectionError as e:
            raise errors.unavailable("Authentication keys unavailable") from e
        except jwt.PyJWTError as e:
            raise errors.unauthenticated() from e
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.audience,
                leeway=30,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except jwt.PyJWTError as e:
            raise errors.unauthenticated() from e
        role = claims.get("role")
        if not isinstance(role, str):
            raise errors.unauthenticated()
        return Principal(sub=str(claims["sub"]), role=role)


async def optional_user(request: Request) -> Principal | None:
    """GET routes: anonymous allowed, but a token that is present must be valid."""
    header = request.headers.get("authorization")
    if header is None:
        return None
    if not header.startswith("Bearer "):
        raise errors.unauthenticated()
    verifier: JwtVerifier = request.app.state.verifier
    return await verifier.verify(header[7:].strip())


async def require_admin(request: Request) -> Principal:
    principal = await optional_user(request)
    if principal is None:
        raise errors.unauthenticated()
    if not principal.is_admin:
        raise errors.forbidden()
    return principal
