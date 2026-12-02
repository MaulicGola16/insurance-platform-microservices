"""JWT verification against auth-service JWKS (RS256, iss, aud, exp) and FastAPI role dependencies."""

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
    token: str

    @property
    def is_admin(self) -> bool:
        return self.role == "ADMIN"

    @property
    def is_staff(self) -> bool:
        return self.role in ("AGENT", "ADMIN")


class KeyResolver(Protocol):
    def key_for(self, token: str) -> Any: ...


class JwksKeyResolver:
    """Production resolver: PyJWKClient caches keys and refetches on an unknown `kid`."""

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
            # PyJWKClient does blocking I/O on cache misses — keep it off the event loop
            key = await asyncio.to_thread(self.resolver.key_for, token)
        except jwt.PyJWKClientConnectionError as e:
            raise errors.dependency_unavailable("Authentication keys") from e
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
        return Principal(sub=str(claims["sub"]), role=role, token=token)


async def _principal(request: Request) -> Principal | None:
    header = request.headers.get("authorization")
    if header is None:
        return None
    if not header.startswith("Bearer "):
        raise errors.unauthenticated()
    verifier: JwtVerifier = request.app.state.verifier
    return await verifier.verify(header[7:].strip())


async def require_user(request: Request) -> Principal:
    """Any end-user role. SERVICE tokens are rejected: knowledge is always read as a person."""
    principal = await _principal(request)
    if principal is None:
        raise errors.unauthenticated()
    if principal.role not in ("CUSTOMER", "AGENT", "ADMIN"):
        raise errors.forbidden()
    return principal


async def require_staff(request: Request) -> Principal:
    principal = await require_user(request)
    if not principal.is_staff:
        raise errors.forbidden()
    return principal


async def require_admin(request: Request) -> Principal:
    principal = await require_user(request)
    if not principal.is_admin:
        raise errors.forbidden()
    return principal
