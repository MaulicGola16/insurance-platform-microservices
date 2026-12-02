"""HTTP tests on real PostgreSQL — ported from the former NestJS e2e suite (spec AC1-AC8 + error table)."""

import uuid

import jwt
import pytest
from openapi_core import OpenAPI
from openapi_core.testing import MockRequest, MockResponse
from sqlalchemy import text

from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, SERVICE_DIR, SERVICE_SECRET, signup_body

SPEC = OpenAPI.from_file_path(str(SERVICE_DIR.parents[1] / "specs" / "contracts" / "openapi" / "auth.yaml"))


def assert_contract(resp):
    req = MockRequest("http://localhost:3001", resp.request.method.lower(), resp.request.url.path)
    SPEC.validate_response(
        req, MockResponse(resp.content, status_code=resp.status_code, content_type="application/json")
    )


async def signup(ctx, **overrides):
    return await ctx.client.post("/auth/signup", json=signup_body(**overrides))


async def login(ctx, email, password):
    return await ctx.client.post("/auth/login", json={"email": email, "password": password})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def admin_token(ctx):
    res = await login(ctx, ADMIN_EMAIL, ADMIN_PASSWORD)
    assert res.status_code == 200  # BR-15 bootstrap admin exists
    return res.json()["accessToken"]


async def create_agent(ctx, admin, email="agent@example.com"):
    res = await ctx.client.post(
        "/auth/users",
        headers=bearer(admin),
        json={"email": email, "password": "AgentPass123", "fullName": "Agent Smith", "role": "AGENT"},
    )
    assert res.status_code == 201
    assert_contract(res)
    token = (await login(ctx, email, "AgentPass123")).json()["accessToken"]
    return res.json()["id"], token


# ------------------------------------------------------------------ signup
async def test_ac1_creates_customer_and_ignores_role(ctx):
    res = await signup(ctx, role="ADMIN")
    assert res.status_code == 201
    body = res.json()
    assert (body["user"]["role"], body["tokenType"], body["expiresIn"]) == ("CUSTOMER", "Bearer", 900)
    assert_contract(res)


async def test_br2_lowercases_email_and_rejects_duplicates(ctx):
    assert (await signup(ctx, email="Dup@Example.com")).status_code == 201
    res = await signup(ctx, email="dup@example.com")
    assert (res.status_code, res.json()["code"]) == (409, "EMAIL_TAKEN")
    assert res.json()["correlationId"]


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"password": "short1A"}, "password"),
        ({"password": "NoDigitsHere"}, "password"),
        ({"phone": "98765"}, "phone"),
        ({"dateOfBirth": "1990-13-45"}, "dateOfBirth"),
        ({"isAdmin": True}, "isAdmin"),
    ],
)
async def test_signup_validation(ctx, overrides, field):
    res = await signup(ctx, **overrides)
    assert (res.status_code, res.json()["code"]) == (400, "VALIDATION_ERROR")
    assert field in [d["field"] for d in res.json()["details"]]


async def test_br4_under_18_rejected(ctx):
    ctx.clock.set("2026-06-15T10:00:00+00:00")
    res = await signup(ctx, dateOfBirth="2008-06-16")  # turns 18 tomorrow
    assert res.status_code == 400
    assert res.json()["details"][0]["field"] == "dateOfBirth"
    assert (await signup(ctx, dateOfBirth="2008-06-15")).status_code == 201  # 18 today


# ------------------------------------------------------------------ login
async def test_ac2_access_token_verifies_against_jwks(ctx):
    body = signup_body()
    await ctx.client.post("/auth/signup", json=body)
    res = await login(ctx, body["email"], body["password"])
    assert res.status_code == 200
    assert_contract(res)
    jwks = (await ctx.client.get("/.well-known/jwks.json")).json()
    key = jwt.PyJWK(jwks["keys"][0]).key
    header = jwt.get_unverified_header(res.json()["accessToken"])
    payload = jwt.decode(
        res.json()["accessToken"],
        key,
        algorithms=["RS256"],
        audience="insurance-platform",
        issuer="insurance-auth",
        options={"verify_exp": False},
    )
    assert (header["alg"], header["kid"]) == ("RS256", "test-key-1")
    assert (payload["role"], payload["email"]) == ("CUSTOMER", body["email"])
    assert payload["exp"] - payload["iat"] == 900
    assert payload["jti"] and "agentId" not in payload


async def test_br5_same_401_for_unknown_email_and_wrong_password(ctx):
    body = signup_body()
    await ctx.client.post("/auth/signup", json=body)
    unknown = await login(ctx, "nobody@example.com", "Whatever123")
    wrong = await login(ctx, body["email"], "WrongPass123")
    for res in (unknown, wrong):
        assert (res.status_code, res.json()["code"]) == (401, "INVALID_CREDENTIALS")
        assert res.json()["message"] == unknown.json()["message"]


async def test_ac3_lockout_for_15_minutes(ctx):
    body = signup_body()
    await ctx.client.post("/auth/signup", json=body)
    for _ in range(4):
        assert (await login(ctx, body["email"], "WrongPass123")).status_code == 401
    fifth = await login(ctx, body["email"], "WrongPass123")
    assert (fifth.status_code, fifth.json()["code"]) == (423, "ACCOUNT_LOCKED")
    ctx.clock.advance(14)
    assert (await login(ctx, body["email"], body["password"])).status_code == 423
    ctx.clock.advance(2)
    ok = await login(ctx, body["email"], body["password"])
    assert (ok.status_code, ok.json()["user"]["status"]) == (200, "ACTIVE")


async def test_br6_success_resets_counter(ctx):
    body = signup_body()
    await ctx.client.post("/auth/signup", json=body)
    for _ in range(2):
        for _ in range(4):
            assert (await login(ctx, body["email"], "WrongPass123")).status_code == 401
        assert (await login(ctx, body["email"], body["password"])).status_code == 200


async def test_new_streak_after_expired_lock(ctx):
    body = signup_body()
    await ctx.client.post("/auth/signup", json=body)
    for _ in range(5):
        await login(ctx, body["email"], "WrongPass123")
    ctx.clock.advance(16)
    assert (await login(ctx, body["email"], "WrongPass123")).status_code == 401  # not 423


# ------------------------------------------------------------------ refresh / logout
async def test_refresh_rotates(ctx):
    first = (await signup(ctx)).json()
    res = await ctx.client.post("/auth/refresh", json={"refreshToken": first["refreshToken"]})
    assert res.status_code == 200
    assert res.json()["refreshToken"] != first["refreshToken"]
    assert_contract(res)


async def test_ac4_reuse_revokes_all_tokens(ctx):
    first = (await signup(ctx)).json()
    second = (await ctx.client.post("/auth/refresh", json={"refreshToken": first["refreshToken"]})).json()
    reuse = await ctx.client.post("/auth/refresh", json={"refreshToken": first["refreshToken"]})
    assert (reuse.status_code, reuse.json()["code"]) == (401, "INVALID_REFRESH_TOKEN")
    after = await ctx.client.post("/auth/refresh", json={"refreshToken": second["refreshToken"]})
    assert after.status_code == 401


async def test_unknown_and_expired_refresh_tokens(ctx):
    assert (
        await ctx.client.post("/auth/refresh", json={"refreshToken": "not-a-real-token"})
    ).status_code == 401
    tokens = (await signup(ctx)).json()
    ctx.clock.advance(7 * 24 * 60 + 1)
    assert (
        await ctx.client.post("/auth/refresh", json={"refreshToken": tokens["refreshToken"]})
    ).status_code == 401


async def test_br10_logout_is_idempotent(ctx):
    t = (await signup(ctx)).json()
    for _ in range(2):
        res = await ctx.client.post(
            "/auth/logout", headers=bearer(t["accessToken"]), json={"refreshToken": t["refreshToken"]}
        )
        assert res.status_code == 204
    assert (
        await ctx.client.post("/auth/refresh", json={"refreshToken": t["refreshToken"]})
    ).status_code == 401


async def test_br10_logout_cannot_revoke_someone_elses_token(ctx):
    a = (await signup(ctx)).json()
    b = (await signup(ctx)).json()
    res = await ctx.client.post(
        "/auth/logout", headers=bearer(a["accessToken"]), json={"refreshToken": b["refreshToken"]}
    )
    assert res.status_code == 204
    assert (
        await ctx.client.post("/auth/refresh", json={"refreshToken": b["refreshToken"]})
    ).status_code == 200


# ------------------------------------------------------------------ me / token checks
async def test_me_returns_profile_without_secrets(ctx):
    t = (await signup(ctx)).json()
    res = await ctx.client.get("/auth/me", headers=bearer(t["accessToken"]))
    assert res.status_code == 200
    assert res.json()["id"] == t["user"]["id"]
    assert "passwordHash" not in res.json()
    assert_contract(res)


@pytest.mark.parametrize("header", [None, "Bearer abc.def.ghi", "Basic dXNlcjpwYXNz"])
async def test_bad_auth_headers_are_401(ctx, header):
    res = await ctx.client.get("/auth/me", headers={"Authorization": header} if header else {})
    assert (res.status_code, res.json()["code"]) == (401, "UNAUTHENTICATED")


async def test_expired_access_token_is_401(ctx):
    t = (await signup(ctx)).json()
    ctx.clock.advance(16)
    assert (await ctx.client.get("/auth/me", headers=bearer(t["accessToken"]))).status_code == 401


async def test_alg_none_token_is_rejected(ctx):
    token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "role": "ADMIN",
            "iss": "insurance-auth",
            "aud": "insurance-platform",
            "exp": 9999999999,
        },
        key=None,
        algorithm="none",
    )
    assert (await ctx.client.get("/auth/me", headers=bearer(token))).status_code == 401


# ------------------------------------------------------------------ admin & agent management
async def test_ac5_assignment(ctx):
    admin = await admin_token(ctx)
    agent_id, agent_token = await create_agent(ctx, admin)
    customer_body = signup_body()
    customer = (await ctx.client.post("/auth/signup", json=customer_body)).json()["user"]

    assign = await ctx.client.put(
        f"/auth/users/{customer['id']}/agent", headers=bearer(admin), json={"agentId": agent_id}
    )
    assert (assign.status_code, assign.json()["assignedAgentId"]) == (200, agent_id)
    assert_contract(assign)

    relogin = (await login(ctx, customer_body["email"], customer_body["password"])).json()
    assert jwt.decode(relogin["accessToken"], options={"verify_signature": False})["agentId"] == agent_id

    mine = await ctx.client.get("/auth/agents/me/customers", headers=bearer(agent_token))
    assert [u["id"] for u in mine.json()["items"]] == [customer["id"]]
    assert_contract(mine)
    assert (
        await ctx.client.get(f"/auth/users/{customer['id']}", headers=bearer(agent_token))
    ).status_code == 200

    unassign = await ctx.client.put(
        f"/auth/users/{customer['id']}/agent", headers=bearer(admin), json={"agentId": None}
    )
    assert unassign.json()["assignedAgentId"] is None


async def test_ac6_agent_cannot_read_unassigned_customer(ctx):
    admin = await admin_token(ctx)
    _, agent_token = await create_agent(ctx, admin)
    customer = (await signup(ctx)).json()["user"]
    res = await ctx.client.get(f"/auth/users/{customer['id']}", headers=bearer(agent_token))
    assert (res.status_code, res.json()["code"]) == (403, "FORBIDDEN")


async def test_ac7_customer_cannot_create_users(ctx):
    t = (await signup(ctx)).json()
    res = await ctx.client.post(
        "/auth/users",
        headers=bearer(t["accessToken"]),
        json={"email": "x@example.com", "password": "AgentPass123", "fullName": "X Y", "role": "ADMIN"},
    )
    assert res.status_code == 403


async def test_customer_reads_only_self(ctx):
    a = (await signup(ctx)).json()
    b = (await signup(ctx)).json()
    assert (
        await ctx.client.get(f"/auth/users/{a['user']['id']}", headers=bearer(a["accessToken"]))
    ).status_code == 200
    assert (
        await ctx.client.get(f"/auth/users/{b['user']['id']}", headers=bearer(a["accessToken"]))
    ).status_code == 403


async def test_br11_invalid_assignments(ctx):
    admin = await admin_token(ctx)
    agent_id, _ = await create_agent(ctx, admin)
    customer = (await signup(ctx)).json()["user"]
    not_customer = await ctx.client.put(
        f"/auth/users/{agent_id}/agent", headers=bearer(admin), json={"agentId": agent_id}
    )
    assert (not_customer.status_code, not_customer.json()["code"]) == (422, "INVALID_ASSIGNMENT")
    not_agent = await ctx.client.put(
        f"/auth/users/{customer['id']}/agent", headers=bearer(admin), json={"agentId": customer["id"]}
    )
    assert not_agent.status_code == 422
    missing = await ctx.client.put(f"/auth/users/{customer['id']}/agent", headers=bearer(admin), json={})
    assert missing.status_code == 400
    unknown = await ctx.client.put(
        f"/auth/users/{uuid.uuid4()}/agent", headers=bearer(admin), json={"agentId": agent_id}
    )
    assert unknown.status_code == 404


async def test_ac8_disable_and_reenable(ctx):
    admin = await admin_token(ctx)
    body = signup_body()
    t = (await ctx.client.post("/auth/signup", json=body)).json()
    disabled = await ctx.client.patch(
        f"/auth/users/{t['user']['id']}", headers=bearer(admin), json={"status": "DISABLED"}
    )
    assert (disabled.status_code, disabled.json()["status"]) == (200, "DISABLED")
    assert_contract(disabled)
    assert (
        await ctx.client.post("/auth/refresh", json={"refreshToken": t["refreshToken"]})
    ).status_code == 401
    res = await login(ctx, body["email"], body["password"])
    assert (res.status_code, res.json()["code"]) == (401, "INVALID_CREDENTIALS")
    enabled = await ctx.client.patch(
        f"/auth/users/{t['user']['id']}", headers=bearer(admin), json={"status": "ACTIVE"}
    )
    assert enabled.status_code == 200
    assert (await login(ctx, body["email"], body["password"])).status_code == 200


async def test_br13_admin_unlocks_early_and_cannot_disable_self(ctx):
    admin = await admin_token(ctx)
    body = signup_body()
    t = (await ctx.client.post("/auth/signup", json=body)).json()
    for _ in range(5):
        await login(ctx, body["email"], "WrongPass123")
    assert (await login(ctx, body["email"], body["password"])).status_code == 423
    await ctx.client.patch(f"/auth/users/{t['user']['id']}", headers=bearer(admin), json={"status": "ACTIVE"})
    assert (await login(ctx, body["email"], body["password"])).status_code == 200

    me = (await ctx.client.get("/auth/me", headers=bearer(admin))).json()
    res = await ctx.client.patch(
        f"/auth/users/{me['id']}", headers=bearer(admin), json={"status": "DISABLED"}
    )
    assert res.status_code == 403
    missing = await ctx.client.patch(
        f"/auth/users/{uuid.uuid4()}", headers=bearer(admin), json={"status": "ACTIVE"}
    )
    assert missing.status_code == 404


async def test_list_users_with_filter_and_pagination(ctx):
    admin = await admin_token(ctx)
    await signup(ctx)
    await signup(ctx)
    res = await ctx.client.get("/auth/users?role=CUSTOMER&page=0&size=1", headers=bearer(admin))
    assert res.status_code == 200
    assert {k: res.json()[k] for k in ("page", "size", "total")} == {"page": 0, "size": 1, "total": 2}
    assert len(res.json()["items"]) == 1
    assert_contract(res)
    assert (await ctx.client.get("/auth/users?size=101", headers=bearer(admin))).status_code == 400


async def test_unknown_user_and_duplicate_staff_email(ctx):
    admin = await admin_token(ctx)
    res = await ctx.client.get(f"/auth/users/{uuid.uuid4()}", headers=bearer(admin))
    assert (res.status_code, res.json()["code"]) == (404, "NOT_FOUND")
    bad_uuid = await ctx.client.get("/auth/users/not-a-uuid", headers=bearer(admin))
    assert (bad_uuid.status_code, bad_uuid.json()["code"]) == (400, "VALIDATION_ERROR")
    await create_agent(ctx, admin, "dup-agent@example.com")
    dup = await ctx.client.post(
        "/auth/users",
        headers=bearer(admin),
        json={
            "email": "dup-agent@example.com",
            "password": "AgentPass123",
            "fullName": "Dup",
            "role": "AGENT",
        },
    )
    assert dup.status_code == 409


# ------------------------------------------------------------------ service tokens
async def service_token(ctx):
    res = await ctx.client.post(
        "/internal/token", json={"clientId": "notification-service", "clientSecret": SERVICE_SECRET}
    )
    assert res.status_code == 200
    return res.json()


async def test_br14_service_token(ctx):
    body = await service_token(ctx)
    assert body["expiresIn"] == 300
    claims = jwt.decode(body["accessToken"], options={"verify_signature": False})
    assert (claims["sub"], claims["role"]) == ("notification-service", "SERVICE")
    assert jwt.get_unverified_header(body["accessToken"])["kid"] == "test-key-1"


@pytest.mark.parametrize(
    "body",
    [
        {"clientId": "notification-service", "clientSecret": "wrong-secret"},
        {"clientId": "unknown-service", "clientSecret": SERVICE_SECRET},
    ],
)
async def test_bad_client_credentials(ctx, body):
    res = await ctx.client.post("/internal/token", json=body)
    assert (res.status_code, res.json()["code"]) == (401, "INVALID_CLIENT")


async def test_internal_contact_lookup_requires_service_token(ctx):
    t = (await signup(ctx)).json()
    svc = (await service_token(ctx))["accessToken"]
    ok = await ctx.client.get(f"/internal/users/{t['user']['id']}", headers=bearer(svc))
    assert ok.status_code == 200
    assert {k: ok.json()[k] for k in ("id", "email", "phone")} == {
        "id": t["user"]["id"],
        "email": t["user"]["email"],
        "phone": "+919876543210",
    }
    assert_contract(ok)
    user_call = await ctx.client.get(f"/internal/users/{t['user']['id']}", headers=bearer(t["accessToken"]))
    assert user_call.status_code == 403
    assert (await ctx.client.get("/auth/me", headers=bearer(svc))).status_code == 403  # SERVICE on user route
    missing = await ctx.client.get(f"/internal/users/{uuid.uuid4()}", headers=bearer(svc))
    assert missing.status_code == 404


# ------------------------------------------------------------------ system
async def test_health_up_and_down(ctx):
    res = await ctx.client.get("/health")
    assert (res.status_code, res.json()) == (
        200,
        {"status": "UP", "checks": {"database": "UP", "signingKey": "UP"}},
    )
    await ctx.engine.dispose()
    ctx.app.state.engine = _BrokenEngine()
    down = await ctx.client.get("/health")
    assert (down.status_code, down.json()["status"]) == (503, "DOWN")


class _BrokenEngine:
    def connect(self):
        raise ConnectionRefusedError("database down")


async def test_jwks_has_one_public_rs256_key(ctx):
    keys = (await ctx.client.get("/.well-known/jwks.json")).json()["keys"]
    assert len(keys) == 1
    assert {k: keys[0][k] for k in ("kty", "alg", "use", "kid")} == {
        "kty": "RSA",
        "alg": "RS256",
        "use": "sig",
        "kid": "test-key-1",
    }
    assert "d" not in keys[0]


async def test_correlation_id_echo_and_replace(ctx):
    good = await ctx.client.get("/health", headers={"X-Correlation-Id": "abc-123"})
    assert good.headers["x-correlation-id"] == "abc-123"
    bad = await ctx.client.get("/health", headers={"X-Correlation-Id": "bad id with spaces"})
    assert bad.headers["x-correlation-id"] != "bad id with spaces"


async def test_unknown_route_malformed_json_and_oversized_body(ctx):
    res = await ctx.client.get("/nope")
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND" and res.json()["correlationId"]
    malformed = await ctx.client.post(
        "/auth/login", content=b'{"email":', headers={"Content-Type": "application/json"}
    )
    assert (malformed.status_code, malformed.json()["code"]) == (400, "VALIDATION_ERROR")
    big = await ctx.client.post(
        "/auth/login", content=b"x" * (101 * 1024), headers={"Content-Type": "application/json"}
    )
    assert (big.status_code, big.json()["code"]) == (413, "PAYLOAD_TOO_LARGE")


async def test_database_outage_maps_to_503(ctx):
    # point the service at a database that doesn't exist; health/login must not leak internals
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.services.auth_service import AuthService

    dead = create_async_engine("postgresql+asyncpg://postgres@127.0.0.1:1/none")
    svc = ctx.app.state.auth_service
    ctx.app.state.auth_service = AuthService(dead, svc.settings, svc.tokens, svc.passwords, svc.clock)
    res = await login(ctx, "a@b.co", "Whatever123")
    assert (res.status_code, res.json()["code"]) == (503, "SERVICE_UNAVAILABLE")
    await dead.dispose()


async def test_schema_has_business_check_constraints(ctx):
    async with ctx.engine.connect() as conn:
        names = set(
            (
                await conn.execute(
                    text(
                        "select conname from pg_constraint"
                        " where conrelid = 'users'::regclass and contype = 'c'"
                    )
                )
            ).scalars()
        )
    assert {"users_agent_only_for_customers", "users_customer_requires_dob"} <= names
