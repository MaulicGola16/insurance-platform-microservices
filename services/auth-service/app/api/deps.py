"""Auth dependencies: bearer token → Principal; role checks (SERVICE tokens only where requested)."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request

from app.core import errors
from app.services.auth_service import AuthService
from app.services.tokens import Principal, Tokens


def service(request: Request) -> AuthService:
    svc: AuthService = request.app.state.auth_service
    return svc


Svc = Annotated[AuthService, Depends(service)]


async def principal(request: Request) -> Principal:
    header = request.headers.get("authorization")
    if header is None or not header.startswith("Bearer "):
        raise errors.unauthenticated()
    tokens: Tokens = request.app.state.tokens
    return tokens.verify(header[7:].strip())


async def any_user(p: Annotated[Principal, Depends(principal)]) -> Principal:
    """Routes without explicit roles are for users only — SERVICE tokens are rejected (RolesGuard parity)."""
    if p.role == "SERVICE":
        raise errors.forbidden()
    return p


def roles(*allowed: str) -> Callable[[Principal], Awaitable[Principal]]:
    async def _check(p: Annotated[Principal, Depends(principal)]) -> Principal:
        if p.role not in allowed:
            raise errors.forbidden()
        return p

    return _check


User = Annotated[Principal, Depends(any_user)]
Admin = Annotated[Principal, Depends(roles("ADMIN"))]
Agent = Annotated[Principal, Depends(roles("AGENT"))]
Staff = Annotated[Principal, Depends(roles("ADMIN", "AGENT", "CUSTOMER"))]
ServiceCaller = Annotated[Principal, Depends(roles("SERVICE"))]
