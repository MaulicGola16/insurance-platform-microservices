"""All HTTP routes (auth.yaml). Thin: parse → service → respond."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import Admin, Agent, ServiceCaller, Staff, Svc, User
from app.schemas.auth import (
    AssignAgentRequest,
    CreateUserRequest,
    LoginRequest,
    RefreshTokenRequest,
    Role,
    ServiceTokenRequest,
    SignupRequest,
    UpdateProfileRequest,
    UpdateStatusRequest,
)

router = APIRouter()
Page = Annotated[int, Query(ge=0)]
Size = Annotated[int, Query(ge=1, le=100)]
UserId = Annotated[UUID, Path()]


# ---------------------------------------------------------------- auth
@router.post("/auth/signup", status_code=201)
async def signup(body: SignupRequest, svc: Svc) -> dict[str, Any]:
    return await svc.signup(body)


@router.post("/auth/login")
async def login(body: LoginRequest, svc: Svc) -> dict[str, Any]:
    return await svc.login(body)


@router.post("/auth/refresh")
async def refresh(body: RefreshTokenRequest, svc: Svc) -> dict[str, Any]:
    return await svc.refresh(body.refreshToken)


@router.post("/auth/logout", status_code=204)
async def logout(body: RefreshTokenRequest, user: User, svc: Svc) -> Response:
    await svc.logout(user.sub, body.refreshToken)
    return Response(status_code=204)


@router.get("/auth/me")
async def me(user: User, svc: Svc) -> dict[str, Any]:
    return await svc.me(user.sub)


@router.patch("/auth/me")
async def update_me(body: UpdateProfileRequest, user: User, svc: Svc) -> dict[str, Any]:
    return await svc.update_me(user.sub, body)


# ---------------------------------------------------------------- users
@router.get("/auth/users")
async def list_users(
    _: Admin, svc: Svc, role: Role | None = None, page: Page = 0, size: Size = 20
) -> dict[str, Any]:
    return await svc.list_users(role, page, size)


@router.post("/auth/users", status_code=201)
async def create_user(body: CreateUserRequest, _: Admin, svc: Svc) -> dict[str, Any]:
    return await svc.create_user(body)


@router.get("/auth/agents/me/customers")
async def my_customers(agent: Agent, svc: Svc, page: Page = 0, size: Size = 20) -> dict[str, Any]:
    return await svc.list_users("CUSTOMER", page, size, agent_id=agent.sub)


@router.get("/auth/users/{user_id}")
async def get_user(user_id: UserId, caller: Staff, svc: Svc) -> dict[str, Any]:
    return await svc.get_user(caller, user_id)


@router.patch("/auth/users/{user_id}")
async def update_status(
    user_id: UserId, body: UpdateStatusRequest, caller: Admin, svc: Svc
) -> dict[str, Any]:
    return await svc.update_status(caller, user_id, body.status)


@router.put("/auth/users/{user_id}/agent")
async def assign_agent(user_id: UserId, body: AssignAgentRequest, _: Admin, svc: Svc) -> dict[str, Any]:
    return await svc.assign_agent(user_id, body.agentId)


# ---------------------------------------------------------------- internal (never routed by the gateway)
@router.post("/internal/token")
async def service_token(body: ServiceTokenRequest, svc: Svc) -> dict[str, Any]:
    return svc.service_token(body.clientId, body.clientSecret)


@router.get("/internal/users/{user_id}")
async def contact(user_id: UserId, _: ServiceCaller, svc: Svc) -> dict[str, Any]:
    return await svc.contact(user_id)


# ---------------------------------------------------------------- system
@router.get("/.well-known/jwks.json")
async def jwks(request: Request) -> dict[str, Any]:
    return {"keys": [request.app.state.keys.public_jwk]}


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    database = "UP"
    try:
        async with request.app.state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        database = "DOWN"
    status = "UP" if database == "UP" else "DOWN"
    return JSONResponse(
        {"status": status, "checks": {"database": database, "signingKey": "UP"}},
        status_code=200 if status == "UP" else 503,
    )
