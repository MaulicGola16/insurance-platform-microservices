import asyncio
from dataclasses import dataclass

import jwt
from fastapi import HTTPException, Request


@dataclass(frozen=True)
class Principal:
    sub: str
    role: str

async def require_user(request: Request) -> Principal:
    header = request.headers.get("authorization")
    if not header or not header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")
    verifier = request.app.state.verifier
    try:
        key = await asyncio.to_thread(verifier.get_key, header[7:].strip())
        claims = jwt.decode(header[7:].strip(), key, algorithms=["RS256"], issuer=verifier.issuer, audience=verifier.audience)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Unauthorized")
    role = claims.get("role")
    if role not in ("CUSTOMER", "AGENT", "ADMIN"):
        raise HTTPException(status_code=403, detail="Forbidden")
    return Principal(sub=str(claims["sub"]), role=str(role))

async def require_admin(request: Request) -> Principal:
    principal = await require_user(request)
    if principal.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Forbidden")
    return principal


class JwtVerifier:
    def __init__(self, jwks_url: str, issuer: str, audience: str):
        self.client = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=600)
        self.issuer = issuer
        self.audience = audience
    def get_key(self, token: str):
        return self.client.get_signing_key_from_jwt(token).key
