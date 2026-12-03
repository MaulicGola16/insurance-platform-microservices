"""JWT verification via auth-service JWKS. End users: CUSTOMER / AGENT / ADMIN. `/internal/**`: SERVICE only."""

import asyncio
from dataclasses import dataclass
from typing import Any

import jwt
from fastapi import HTTPException, Request


@dataclass(frozen=True)
class Principal:
    sub: str
    role: str


class JwtVerifier:
    def __init__(self, jwks_url: str, issuer: str, audience: str):
        self.client = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=600)
        self.issuer = issuer
        self.audience = audience

    def get_key(self, token: str) -> Any:
        return self.client.get_signing_key_from_jwt(token).key


async def _principal(request: Request) -> Principal:
    header = request.headers.get("authorization")
    if not header or not header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="UNAUTHENTICATED")
    token = header[7:].strip()
    verifier = request.app.state.verifier
    try:
        key = await asyncio.to_thread(verifier.get_key, token)
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=verifier.issuer, audience=verifier.audience)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="UNAUTHENTICATED") from None
    return Principal(sub=str(claims.get("sub", "")), role=str(claims.get("role", "")))


async def require_user(request: Request) -> Principal:
    p = await _principal(request)
    if p.role not in ("CUSTOMER", "AGENT", "ADMIN"):
        raise HTTPException(status_code=403, detail="FORBIDDEN")
    return p


async def require_customer(request: Request) -> Principal:
    p = await require_user(request)
    if p.role != "CUSTOMER":
        raise HTTPException(status_code=403, detail="FORBIDDEN")
    return p


async def require_admin(request: Request) -> Principal:
    p = await require_user(request)
    if p.role != "ADMIN":
        raise HTTPException(status_code=403, detail="FORBIDDEN")
    return p


async def require_service(request: Request) -> Principal:
    p = await _principal(request)
    if p.role != "SERVICE":
        raise HTTPException(status_code=403, detail="FORBIDDEN")
    return p
