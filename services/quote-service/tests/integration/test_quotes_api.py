"""HTTP-level tests against real PostgreSQL + fakeredis (Lua). Acceptance criteria AC1-AC8 and error table."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from openapi_core import OpenAPI
from openapi_core.testing import MockRequest, MockResponse
from sqlalchemy import text

from tests.conftest import (
    ADMIN,
    AGENT_1,
    AGENT_2,
    CUSTOMER_A,
    CUSTOMER_B,
    HEALTH_SILVER,
    INACTIVE_PLAN,
    MOTOR_PLAN,
    SERVICE_DIR,
    new_id,
    worked_example,
)

SPEC = OpenAPI.from_file_path(str(SERVICE_DIR.parents[1] / "specs" / "contracts" / "openapi" / "quote.yaml"))


def assert_contract(resp):
    """Validate the response body/status against quote.yaml (T-30)."""
    req = MockRequest("http://localhost:8001", resp.request.method.lower(), resp.request.url.path)
    SPEC.validate_response(
        req, MockResponse(resp.content, status_code=resp.status_code, content_type="application/json")
    )


async def create(ctx, body=None, headers=None):
    resp = await ctx.client.post("/quotes", json=body or worked_example(), headers=headers or {})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def save(ctx, quote_id, sub=CUSTOMER_A, role="CUSTOMER"):
    return await ctx.client.post(f"/quotes/{quote_id}/save", headers=ctx.auth(sub, role))


async def consume(ctx, quote_id, buyer=CUSTOMER_A):
    return await ctx.client.post(
        f"/internal/quotes/{quote_id}/consume", json={"customerId": buyer}, headers=ctx.service
    )


# ---------------------------------------------------------------- create
async def test_ac1_worked_example_anonymous(ctx):
    resp = await ctx.client.post("/quotes", json=worked_example())
    assert resp.status_code == 201
    assert_contract(resp)
    q = resp.json()
    assert (q["breakdown"]["subtotal"], q["breakdown"]["tax"], q["breakdown"]["total"]) == (
        912_347,
        164_222,
        1_076_569,
    )
    assert q["totalPremium"] == 1_076_569
    assert (q["status"], q["customerId"], q["premiumRuleVersion"], q["planName"]) == (
        "ACTIVE",
        None,
        1,
        "Silver",
    )
    expires = datetime.fromisoformat(q["expiresAt"]) - datetime.fromisoformat(q["createdAt"])
    assert expires == timedelta(minutes=30)
    assert resp.headers["x-correlation-id"]


async def test_customer_quote_is_owned_by_caller(ctx):
    q = await create(ctx, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert q["customerId"] == CUSTOMER_A


async def test_plan_is_cached_in_redis(ctx):
    await create(ctx)
    await create(ctx)
    assert ctx.upstreams.calls.count(f"/catalog/plans/{HEALTH_SILVER}") == 1


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        (worked_example(planId=INACTIVE_PLAN), 404, "PLAN_NOT_AVAILABLE"),
        (worked_example(planId=new_id()), 404, "PLAN_NOT_AVAILABLE"),
        (worked_example(age=70, sumInsured=50_000_000) | {"age": 90}, 422, "NOT_INSURABLE"),
        (worked_example(sumInsured=40_000_000), 422, "INVALID_SUM_INSURED"),
        (
            worked_example(planId=MOTOR_PLAN, age=None, vehicleAgeYears=3, termMonths=24, addOns=[]),
            422,
            "INVALID_TERM",
        ),
        (worked_example(addOns=["NOPE"]), 422, "UNKNOWN_ADDON"),
        (worked_example(age=None), 400, "VALIDATION_ERROR"),
        (worked_example(termMonths=6), 400, "VALIDATION_ERROR"),
        (worked_example(unknownField=1), 400, "VALIDATION_ERROR"),
        (worked_example(planId="not-a-uuid"), 400, "VALIDATION_ERROR"),
    ],
)
async def test_create_error_cases(ctx, body, status, code):
    body = {k: v for k, v in body.items() if v is not None}
    resp = await ctx.client.post("/quotes", json=body)
    assert (resp.status_code, resp.json()["code"]) == (status, code)
    assert resp.json()["correlationId"]


async def test_catalog_outage_is_503_dependency_unavailable(ctx):
    ctx.upstreams.catalog_down = True
    resp = await ctx.client.post("/quotes", json=worked_example())
    assert (resp.status_code, resp.json()["code"]) == (503, "DEPENDENCY_UNAVAILABLE")


# ---------------------------------------------------------------- agents (BR-9)
async def test_agent_quotes_for_assigned_customer(ctx):
    q = await create(ctx, worked_example(customerId=CUSTOMER_A), ctx.auth(AGENT_1, "AGENT"))
    assert (q["customerId"], q["createdByAgentId"]) == (CUSTOMER_A, AGENT_1)


async def test_ac7_agent_cannot_quote_for_unassigned_customer(ctx):
    resp = await ctx.client.post(
        "/quotes", json=worked_example(customerId=CUSTOMER_B), headers=ctx.auth(AGENT_1, "AGENT")
    )
    assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN")


async def test_only_agents_may_set_customer_id(ctx):
    resp = await ctx.client.post(
        "/quotes", json=worked_example(customerId=CUSTOMER_A), headers=ctx.auth(CUSTOMER_A, "CUSTOMER")
    )
    assert resp.status_code == 403


# ---------------------------------------------------------------- read (BR-8)
async def test_anonymous_quote_readable_by_id(ctx):
    q = await create(ctx)
    resp = await ctx.client.get(f"/quotes/{q['id']}")
    assert resp.status_code == 200
    assert_contract(resp)


async def test_owned_quote_visibility(ctx):
    q = await create(ctx, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    path = f"/quotes/{q['id']}"
    owner = await ctx.client.get(path, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    admin = await ctx.client.get(path, headers=ctx.auth(ADMIN, "ADMIN"))
    agent = await ctx.client.get(path, headers=ctx.auth(AGENT_1, "AGENT"))  # assigned agent
    other = await ctx.client.get(path, headers=ctx.auth(CUSTOMER_B, "CUSTOMER"))
    anon = await ctx.client.get(path)
    stranger_agent = await ctx.client.get(path, headers=ctx.auth(AGENT_2, "AGENT"))
    assert [r.status_code for r in (owner, admin, agent)] == [200, 200, 200]
    assert (other.status_code, other.json()["code"]) == (404, "QUOTE_NOT_FOUND")  # constitution rule 6
    assert anon.status_code == 404
    assert stranger_agent.status_code == 403


async def test_ac2_active_quote_expires(ctx):
    ctx.settings.quote_ttl_seconds = 1
    ctx.app.state.quote_service.quote_ttl = 1
    q = await create(ctx)
    await asyncio.sleep(1.2)
    resp = await ctx.client.get(f"/quotes/{q['id']}")
    assert (resp.status_code, resp.json()["code"]) == (404, "QUOTE_NOT_FOUND")


async def test_unknown_quote_and_bad_token(ctx):
    assert (await ctx.client.get(f"/quotes/{new_id()}")).status_code == 404
    bad = await ctx.client.get(f"/quotes/{new_id()}", headers={"Authorization": "Bearer junk"})
    assert (bad.status_code, bad.json()["code"]) == (401, "UNAUTHENTICATED")
    expired = await ctx.client.get(
        f"/quotes/{new_id()}", headers={"Authorization": f"Bearer {ctx.token(CUSTOMER_A, 'CUSTOMER', exp=1)}"}
    )
    assert expired.status_code == 401
    wrong_aud = ctx.token(CUSTOMER_A, "CUSTOMER", aud="other")
    assert (
        await ctx.client.get(f"/quotes/{new_id()}", headers={"Authorization": f"Bearer {wrong_aud}"})
    ).status_code == 401


# ---------------------------------------------------------------- save (BR-7)
async def test_ac3_customer_saves_anonymous_quote(ctx):
    q = await create(ctx)
    resp = await save(ctx, q["id"])
    assert resp.status_code == 200
    assert_contract(resp)
    saved = resp.json()
    assert (saved["status"], saved["customerId"]) == ("SAVED", CUSTOMER_A)
    lifetime = datetime.fromisoformat(saved["expiresAt"]) - datetime.now(UTC)
    assert timedelta(days=29, hours=23) < lifetime <= timedelta(days=30)
    assert await ctx.redis.exists(f"quote:{q['id']}") == 0  # moved out of Redis

    listing = await ctx.client.get("/quotes", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert [x["id"] for x in listing.json()["items"]] == [q["id"]]
    assert_contract(listing)

    again = await save(ctx, q["id"])  # idempotent
    assert (again.status_code, again.json()["status"]) == (200, "SAVED")


async def test_save_rules(ctx):
    mine = await create(ctx, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    other = await save(ctx, mine["id"], sub=CUSTOMER_B)
    assert other.status_code == 404
    anon = await create(ctx)
    agent = await save(ctx, anon["id"], sub=AGENT_1, role="AGENT")
    assert agent.status_code == 403
    admin = await save(ctx, anon["id"], sub=ADMIN, role="ADMIN")
    assert admin.status_code == 403
    missing = await save(ctx, new_id())
    assert (missing.status_code, missing.json()["code"]) == (404, "QUOTE_NOT_FOUND")
    unauth = await ctx.client.post(f"/quotes/{anon['id']}/save")
    assert unauth.status_code == 401


async def test_agent_saves_quote_created_for_customer_and_lists_it(ctx):
    q = await create(ctx, worked_example(customerId=CUSTOMER_A), ctx.auth(AGENT_1, "AGENT"))
    assert (await save(ctx, q["id"], sub=AGENT_1, role="AGENT")).status_code == 200
    mine = await ctx.client.get("/quotes", headers=ctx.auth(AGENT_1, "AGENT"))
    for_customer = await ctx.client.get(
        f"/quotes?customerId={CUSTOMER_A}", headers=ctx.auth(AGENT_1, "AGENT")
    )
    not_assigned = await ctx.client.get(
        f"/quotes?customerId={CUSTOMER_B}", headers=ctx.auth(AGENT_1, "AGENT")
    )
    admin = await ctx.client.get(f"/quotes?customerId={CUSTOMER_A}", headers=ctx.auth(ADMIN, "ADMIN"))
    assert [len(r.json().get("items", [])) for r in (mine, for_customer, admin)] == [1, 1, 1]
    assert not_assigned.status_code == 403
    cross = await ctx.client.get(f"/quotes?customerId={CUSTOMER_B}", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert cross.status_code == 403
    assert (await ctx.client.get("/quotes")).status_code == 401


async def test_saved_quote_expiry_and_housekeeping(ctx):
    q = await create(ctx)
    await save(ctx, q["id"])
    ctx.clock.offset_seconds = 31 * 24 * 3600
    gone = await ctx.client.get(f"/quotes/{q['id']}", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert gone.status_code == 404
    assert await ctx.app.state.quote_service.expire_saved() == 1
    async with ctx.engine.connect() as conn:
        status = (await conn.execute(text("SELECT status FROM quotes"))).scalar_one()
    assert status == "EXPIRED"


# ---------------------------------------------------------------- delete (BR-12)
async def test_delete_saved_quote_owner_only(ctx):
    q = await create(ctx)
    await save(ctx, q["id"])
    other = await ctx.client.delete(f"/quotes/{q['id']}", headers=ctx.auth(CUSTOMER_B, "CUSTOMER"))
    agent = await ctx.client.delete(f"/quotes/{q['id']}", headers=ctx.auth(AGENT_2, "AGENT"))
    assert (other.status_code, agent.status_code) == (404, 403)
    ok = await ctx.client.delete(f"/quotes/{q['id']}", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert ok.status_code == 204
    active = await create(ctx, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    not_saved = await ctx.client.delete(f"/quotes/{active['id']}", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert not_saved.status_code == 404


# ---------------------------------------------------------------- compare (BR-11)
async def test_ac8_compare(ctx):
    cheap = await create(ctx, worked_example(sumInsured=30_000_000, addOns=[]))
    mid = await create(ctx, worked_example(sumInsured=50_000_000))
    big = await create(ctx, worked_example(sumInsured=100_000_000))
    resp = await ctx.client.post("/quotes/compare", json={"quoteIds": [big["id"], cheap["id"], mid["id"]]})
    assert resp.status_code == 200
    assert_contract(resp)
    body = resp.json()
    assert (body["cheapestQuoteId"], body["highestSumInsuredQuoteId"]) == (cheap["id"], big["id"])
    assert [q["id"] for q in body["quotes"]] == [big["id"], cheap["id"], mid["id"]]


async def test_compare_tie_breaks_on_earliest_and_validates(ctx):
    first = await create(ctx)
    second = await create(ctx)
    resp = await ctx.client.post("/quotes/compare", json={"quoteIds": [second["id"], first["id"]]})
    assert resp.json()["cheapestQuoteId"] == first["id"]
    dup = await ctx.client.post("/quotes/compare", json={"quoteIds": [first["id"], first["id"]]})
    one = await ctx.client.post("/quotes/compare", json={"quoteIds": [first["id"]]})
    missing = await ctx.client.post("/quotes/compare", json={"quoteIds": [first["id"], new_id()]})
    assert (dup.status_code, one.status_code, missing.status_code) == (400, 400, 404)


# ---------------------------------------------------------------- consume (BR-10)
async def test_consume_active_quote_binds_buyer(ctx):
    q = await create(ctx)
    resp = await consume(ctx, q["id"])
    assert resp.status_code == 200
    assert_contract(resp)
    assert (resp.json()["status"], resp.json()["customerId"]) == ("USED", CUSTOMER_A)
    again = await consume(ctx, q["id"])
    assert (again.status_code, again.json()["code"]) == (409, "QUOTE_USED")


async def test_ac5_concurrent_consume_exactly_one_wins_redis(ctx):
    q = await create(ctx)
    results = await asyncio.gather(*(consume(ctx, q["id"]) for _ in range(5)))
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409, 409]


async def test_ac5_concurrent_consume_exactly_one_wins_postgres(ctx):
    q = await create(ctx)
    await save(ctx, q["id"])
    results = await asyncio.gather(*(consume(ctx, q["id"]) for _ in range(5)))
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409, 409]


async def test_ac6_wrong_buyer_is_403_and_quote_stays_saved(ctx):
    q = await create(ctx)
    await save(ctx, q["id"])  # saved by A
    resp = await consume(ctx, q["id"], buyer=CUSTOMER_B)
    assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN")
    async with ctx.engine.connect() as conn:
        assert (await conn.execute(text("SELECT status FROM quotes"))).scalar_one() == "SAVED"
    redis_owned = await create(ctx, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert (await consume(ctx, redis_owned["id"], buyer=CUSTOMER_B)).status_code == 403


async def test_consume_missing_or_expired_saved_quote(ctx):
    missing = await consume(ctx, new_id())
    assert (missing.status_code, missing.json()["code"]) == (404, "QUOTE_EXPIRED")
    q = await create(ctx)
    await save(ctx, q["id"])
    ctx.clock.offset_seconds = 31 * 24 * 3600
    expired = await consume(ctx, q["id"])
    assert (expired.status_code, expired.json()["code"]) == (404, "QUOTE_EXPIRED")


async def test_consume_requires_policy_service_token(ctx):
    q = await create(ctx)
    path = f"/internal/quotes/{q['id']}/consume"
    body = {"customerId": CUSTOMER_A}
    customer = await ctx.client.post(path, json=body, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    other_service = await ctx.client.post(path, json=body, headers=ctx.auth("payment-service", "SERVICE"))
    none = await ctx.client.post(path, json=body)
    assert (customer.status_code, other_service.status_code, none.status_code) == (403, 403, 401)
    svc_on_public = await ctx.client.get(f"/quotes/{q['id']}", headers=ctx.service)
    assert svc_on_public.status_code == 403


# ---------------------------------------------------------------- health
async def test_health(ctx):
    resp = await ctx.client.get("/health")
    assert resp.json() == {"status": "UP", "checks": {"postgres": "UP", "redis": "UP", "catalog": "UP"}}
    ctx.upstreams.catalog_down = True
    degraded = await ctx.client.get("/health")
    assert (degraded.status_code, degraded.json()["checks"]["catalog"]) == (200, "DEGRADED")


async def test_unknown_route_uses_error_shape(ctx):
    resp = await ctx.client.get("/nope")
    assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")
