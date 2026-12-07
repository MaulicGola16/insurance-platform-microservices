"""HTTP-level tests on real PostgreSQL: acceptance criteria AC1-AC8, error table, idempotency, events."""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from openapi_core import OpenAPI
from openapi_core.testing import MockRequest, MockResponse
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.events.messaging import relay_once
from app.models.tables import OutboxRow, PaymentRow, RefundRow
from app.services.gateway import GatewayResult
from tests.conftest import ADMIN, AGENT_1, AGENT_2, CUSTOMER_A, CUSTOMER_B, PREMIUM, SERVICE_DIR, key_header

SPEC = OpenAPI.from_file_path(
    str(SERVICE_DIR.parents[1] / "specs" / "contracts" / "openapi" / "payment.yaml")
)


def assert_contract(resp):
    req = MockRequest("http://localhost:8082", resp.request.method.lower(), resp.request.url.path)
    SPEC.validate_response(
        req, MockResponse(resp.content, status_code=resp.status_code, content_type="application/json")
    )


def body(policy, token="tok_mock_success", method="CARD"):
    return {"policyId": policy["id"], "method": method, "paymentToken": token}


async def pay(ctx, policy, token="tok_mock_success", key=None, sub=CUSTOMER_A, method="CARD"):
    return await ctx.client.post(
        "/payments",
        json=body(policy, token, method),
        headers={**ctx.auth(sub, "CUSTOMER"), **key_header(key)},
    )


async def outbox(ctx, event_type=None):
    async with ctx.engine.connect() as conn:
        q = "SELECT event_type, payload FROM outbox_event"
        rows = (await conn.execute(text(q + " ORDER BY created_at"))).all()
    return [(t, p) for t, p in rows if event_type is None or t == event_type]


async def count(ctx, model, *conds):
    async with ctx.engine.connect() as conn:
        return (await conn.execute(select(func.count()).select_from(model).where(*conds))).scalar_one()


# ---------------------------------------------------------------- pay
async def test_ac1_successful_payment(ctx):
    policy = ctx.upstreams.add()
    resp = await pay(ctx, policy)
    assert resp.status_code == 201
    assert_contract(resp)
    p = resp.json()
    assert (p["status"], p["amount"], p["customerId"], p["refundedAmount"]) == (
        "SUCCEEDED",
        PREMIUM,
        CUSTOMER_A,
        0,
    )
    assert p["gatewayRef"].startswith("mock_ch_")
    events = await outbox(ctx, "PaymentSucceeded")
    assert len(events) == 1
    data = events[0][1]["data"]
    assert (data["paymentId"], data["policyId"], data["amount"], data["method"]) == (
        p["id"],
        policy["id"],
        PREMIUM,
        "CARD",
    )
    assert events[0][1]["producer"] == "payment-service"
    # SERVICE token used for the internal policy call
    assert ctx.upstreams.policy_auth_headers == ["Bearer svc-token"]


async def test_ac2_replay_returns_same_payment_without_new_charge(ctx):
    policy = ctx.upstreams.add()
    key = str(uuid.uuid4())
    first = await pay(ctx, policy, key=key)
    again = await pay(ctx, policy, key=key)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["id"] == first.json()["id"]
    assert_contract(again)
    assert len(await outbox(ctx)) == 1
    assert await count(ctx, PaymentRow) == 1


async def test_ac3_same_key_different_body_is_409(ctx):
    policy = ctx.upstreams.add()
    key = str(uuid.uuid4())
    await pay(ctx, policy, key=key)
    resp = await pay(ctx, policy, key=key, method="UPI")
    assert (resp.status_code, resp.json()["code"]) == (409, "IDEMPOTENCY_MISMATCH")


async def test_ac4_declined_card_then_retry(ctx):
    policy = ctx.upstreams.add()
    failed = await pay(ctx, policy, token="tok_mock_fail")
    assert failed.status_code == 201
    assert (failed.json()["status"], failed.json()["failureReason"]) == ("FAILED", "CARD_DECLINED")
    ok = await pay(ctx, policy)
    assert ok.json()["status"] == "SUCCEEDED"
    failed_events = await outbox(ctx, "PaymentFailed")
    assert len(failed_events) == 1
    assert (failed_events[0][1]["data"]["attemptNumber"], failed_events[0][1]["data"]["failureReason"]) == (
        1,
        "CARD_DECLINED",
    )


async def test_unknown_token_fails_with_invalid_token(ctx):
    policy = ctx.upstreams.add()
    resp = await pay(ctx, policy, token="tok_something_else")
    assert (resp.status_code, resp.json()["status"], resp.json()["failureReason"]) == (
        201,
        "FAILED",
        "INVALID_TOKEN",
    )


async def test_gateway_timeout_fails_payment(ctx):
    class SlowGateway:
        async def charge(self, amount, currency, token):
            await asyncio.sleep(1)
            return GatewayResult(ok=True, ref="late")

        async def refund(self, ref, amount):
            return GatewayResult(ok=True, ref="r")

    ctx.settings.gateway_timeout_seconds = 0.05
    ctx.build(gateway=SlowGateway())
    policy = ctx.upstreams.add()
    resp = await pay(ctx, policy)
    assert (resp.json()["status"], resp.json()["failureReason"]) == ("FAILED", "GATEWAY_TIMEOUT")


async def test_ac5_already_paid(ctx):
    policy = ctx.upstreams.add()
    await pay(ctx, policy)
    resp = await pay(ctx, policy)
    assert (resp.status_code, resp.json()["code"]) == (409, "ALREADY_PAID")


@pytest.mark.parametrize("status", ["ACTIVE", "CANCELLED", "EXPIRED"])
async def test_policy_not_payable(ctx, status):
    policy = ctx.upstreams.add(status=status)
    resp = await pay(ctx, policy)
    assert (resp.status_code, resp.json()["code"]) == (409, "POLICY_NOT_PAYABLE")


async def test_ac8_customer_b_cannot_pay_or_see_a(ctx):
    policy = ctx.upstreams.add(customer=CUSTOMER_A)
    resp = await pay(ctx, policy, sub=CUSTOMER_B)
    assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN")
    paid = (await pay(ctx, policy)).json()
    listing = await ctx.client.get("/payments", headers=ctx.auth(CUSTOMER_B, "CUSTOMER"))
    assert listing.json()["items"] == []
    by_id = await ctx.client.get(f"/payments/{paid['id']}", headers=ctx.auth(CUSTOMER_B, "CUSTOMER"))
    assert (by_id.status_code, by_id.json()["code"]) == (404, "PAYMENT_NOT_FOUND")  # constitution rule 6


@pytest.mark.parametrize("role,sub", [("AGENT", AGENT_1), ("ADMIN", ADMIN), ("SERVICE", "policy-service")])
async def test_only_customers_pay(ctx, role, sub):
    policy = ctx.upstreams.add()
    resp = await ctx.client.post(
        "/payments", json=body(policy), headers={**ctx.auth(sub, role), **key_header()}
    )
    assert resp.status_code == 403


@pytest.mark.parametrize(
    "headers,payload",
    [
        ({}, None),  # missing Idempotency-Key
        ({"Idempotency-Key": "not-a-uuid"}, None),
        (None, {"amount": 1}),  # amount must never come from the client
        (None, {"method": "CASH"}),
        (None, {"paymentToken": ""}),
    ],
)
async def test_validation_errors(ctx, headers, payload):
    policy = ctx.upstreams.add()
    b = {**body(policy), **(payload or {})}
    h = {**ctx.auth(CUSTOMER_A, "CUSTOMER"), **(key_header() if headers is None else headers)}
    resp = await ctx.client.post("/payments", json=b, headers=h)
    assert (resp.status_code, resp.json()["code"]) == (400, "VALIDATION_ERROR")


async def test_unknown_policy_and_dependency_failures(ctx):
    missing = await pay(ctx, {"id": str(uuid.uuid4())})
    assert (missing.status_code, missing.json()["code"]) == (404, "POLICY_NOT_FOUND")
    ctx.upstreams.policy_down = True
    down = await pay(ctx, ctx.upstreams.add())
    assert (down.status_code, down.json()["code"]) == (503, "DEPENDENCY_UNAVAILABLE")


async def test_auth_token_endpoint_down_is_503(ctx):
    ctx.upstreams.auth_down = True
    resp = await pay(ctx, ctx.upstreams.add())
    assert (resp.status_code, resp.json()["code"]) == (503, "DEPENDENCY_UNAVAILABLE")


async def test_service_token_is_cached(ctx):
    await pay(ctx, ctx.upstreams.add())
    await pay(ctx, ctx.upstreams.add())
    assert ctx.upstreams.token_calls == 1


async def test_auth_required(ctx):
    assert (await ctx.client.get("/payments")).status_code == 401
    bad = await ctx.client.get("/payments", headers={"Authorization": "Bearer junk"})
    assert (bad.status_code, bad.json()["code"]) == (401, "UNAUTHENTICATED")
    expired = ctx.token(CUSTOMER_A, "CUSTOMER", exp=1)
    assert (
        await ctx.client.get("/payments", headers={"Authorization": f"Bearer {expired}"})
    ).status_code == 401


# ---------------------------------------------------------------- concurrency (BR-3, BR-4)
async def test_concurrent_same_key_creates_one_payment(ctx):
    policy = ctx.upstreams.add()
    key = str(uuid.uuid4())
    results = await asyncio.gather(*(pay(ctx, policy, key=key) for _ in range(5)))
    assert sorted(r.status_code for r in results).count(201) == 1
    assert all(r.status_code in (200, 201) for r in results)
    assert len({r.json()["id"] for r in results}) == 1
    assert await count(ctx, PaymentRow) == 1


async def test_concurrent_different_keys_charge_once(ctx):
    policy = ctx.upstreams.add()
    results = await asyncio.gather(*(pay(ctx, policy) for _ in range(5)))
    assert sorted(r.status_code for r in results) == [201, 409, 409, 409, 409]
    assert await count(ctx, PaymentRow, PaymentRow.status == "SUCCEEDED") == 1


# ---------------------------------------------------------------- reads (BR-11)
async def test_visibility_and_filters(ctx):
    a1 = (await pay(ctx, ctx.upstreams.add(customer=CUSTOMER_A, agent=AGENT_1))).json()
    a2 = (await pay(ctx, ctx.upstreams.add(customer=CUSTOMER_A, agent=AGENT_1), token="tok_mock_fail")).json()
    b1 = (await pay(ctx, ctx.upstreams.add(customer=CUSTOMER_B, agent=None), sub=CUSTOMER_B)).json()

    def ids(resp):
        return {p["id"] for p in resp.json()["items"]}

    cust = await ctx.client.get("/payments", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    agent = await ctx.client.get("/payments", headers=ctx.auth(AGENT_1, "AGENT"))
    other_agent = await ctx.client.get("/payments", headers=ctx.auth(AGENT_2, "AGENT"))
    admin = await ctx.client.get("/payments", headers=ctx.auth(ADMIN, "ADMIN"))
    assert ids(cust) == ids(agent) == {a1["id"], a2["id"]}
    assert ids(other_agent) == set()
    assert ids(admin) == {a1["id"], a2["id"], b1["id"]}
    assert_contract(admin)

    failed = await ctx.client.get("/payments?status=FAILED", headers=ctx.auth(ADMIN, "ADMIN"))
    by_policy = await ctx.client.get(f"/payments?policyId={b1['policyId']}", headers=ctx.auth(ADMIN, "ADMIN"))
    page = await ctx.client.get("/payments?size=2&page=1", headers=ctx.auth(ADMIN, "ADMIN"))
    assert ids(failed) == {a2["id"]}
    assert ids(by_policy) == {b1["id"]}
    assert (page.json()["total"], len(page.json()["items"])) == (3, 1)

    owner = await ctx.client.get(f"/payments/{a1['id']}", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assigned = await ctx.client.get(f"/payments/{a1['id']}", headers=ctx.auth(AGENT_1, "AGENT"))
    stranger = await ctx.client.get(f"/payments/{a1['id']}", headers=ctx.auth(AGENT_2, "AGENT"))
    assert (owner.status_code, assigned.status_code, stranger.status_code) == (200, 200, 403)
    assert_contract(owner)
    missing = await ctx.client.get(f"/payments/{uuid.uuid4()}", headers=ctx.auth(ADMIN, "ADMIN"))
    assert (missing.status_code, missing.json()["code"]) == (404, "PAYMENT_NOT_FOUND")


# ---------------------------------------------------------------- refunds (BR-8..BR-10)
async def refund(ctx, payment_id, amount, key=None, sub=ADMIN, role="ADMIN", reason="goodwill"):
    return await ctx.client.post(
        f"/payments/{payment_id}/refunds",
        json={"amount": amount, "reason": reason},
        headers={**ctx.auth(sub, role), **key_header(key)},
    )


async def test_ac6_refund_exceeding_balance(ctx):
    p = (await pay(ctx, ctx.upstreams.add())).json()
    first = await refund(ctx, p["id"], 1_000_000)
    assert first.status_code == 201
    assert_contract(first)
    assert first.json()["status"] == "PROCESSED"
    too_much = await refund(ctx, p["id"], 100_000)
    assert (too_much.status_code, too_much.json()["code"]) == (422, "REFUND_EXCEEDS_BALANCE")
    rest = await refund(ctx, p["id"], PREMIUM - 1_000_000)
    assert rest.status_code == 201
    payment = (await ctx.client.get(f"/payments/{p['id']}", headers=ctx.auth(ADMIN, "ADMIN"))).json()
    assert payment["refundedAmount"] == PREMIUM
    listed = await ctx.client.get(f"/payments/{p['id']}/refunds", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert [r["amount"] for r in listed.json()["items"]] == [1_000_000, PREMIUM - 1_000_000]
    assert_contract(listed)
    events = await outbox(ctx, "RefundProcessed")
    assert [e[1]["data"]["amount"] for e in events] == [1_000_000, PREMIUM - 1_000_000]


async def test_refund_rules(ctx):
    failed = (await pay(ctx, ctx.upstreams.add(), token="tok_mock_fail")).json()
    not_refundable = await refund(ctx, failed["id"], 100)
    assert (not_refundable.status_code, not_refundable.json()["code"]) == (422, "NOT_REFUNDABLE")
    ok = (await pay(ctx, ctx.upstreams.add())).json()
    customer = await refund(ctx, ok["id"], 100, sub=CUSTOMER_A, role="CUSTOMER")
    assert customer.status_code == 403
    missing = await refund(ctx, uuid.uuid4(), 100)
    assert (missing.status_code, missing.json()["code"]) == (404, "PAYMENT_NOT_FOUND")
    zero = await refund(ctx, ok["id"], 0)
    assert zero.status_code == 400
    no_key = await ctx.client.post(
        f"/payments/{ok['id']}/refunds", json={"amount": 1, "reason": "x"}, headers=ctx.auth(ADMIN, "ADMIN")
    )
    assert no_key.status_code == 400
    other = await ctx.client.get(f"/payments/{ok['id']}/refunds", headers=ctx.auth(CUSTOMER_B, "CUSTOMER"))
    assert other.status_code == 404


async def test_refund_idempotency(ctx):
    p = (await pay(ctx, ctx.upstreams.add())).json()
    key = str(uuid.uuid4())
    first = await refund(ctx, p["id"], 5_000, key=key)
    again = await refund(ctx, p["id"], 5_000, key=key)
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    mismatch = await refund(ctx, p["id"], 6_000, key=key)
    assert (mismatch.status_code, mismatch.json()["code"]) == (409, "IDEMPOTENCY_MISMATCH")
    assert await count(ctx, RefundRow) == 1


# ---------------------------------------------------------------- PolicyCancelled consumer (BR-9)
def cancelled(policy_id, refund_amount, event_id=None):
    return {
        "eventId": event_id or str(uuid.uuid4()),
        "eventType": "PolicyCancelled",
        "eventVersion": 1,
        "occurredAt": datetime.now(UTC).isoformat(),
        "producer": "policy-service",
        "data": {
            "policyId": policy_id,
            "customerId": CUSTOMER_A,
            "previousStatus": "ACTIVE",
            "reason": "CUSTOMER_REQUEST",
            "refundAmount": refund_amount,
        },
    }


async def test_ac7_policy_cancelled_delivered_twice(ctx):
    policy = ctx.upstreams.add()
    p = (await pay(ctx, policy)).json()
    event = cancelled(policy["id"], 781_618)
    svc = ctx.app.state.payment_service
    await svc.on_policy_cancelled(event)
    await svc.on_policy_cancelled(event)
    refunds = (await ctx.client.get(f"/payments/{p['id']}/refunds", headers=ctx.auth(ADMIN, "ADMIN"))).json()
    assert [(r["amount"], r["status"], r["initiatedBy"]) for r in refunds["items"]] == [
        (781_618, "PROCESSED", "SYSTEM")
    ]
    assert refunds["items"][0]["reason"] == "Policy cancelled: CUSTOMER_REQUEST"
    assert len(await outbox(ctx, "RefundProcessed")) == 1
    payment = (await ctx.client.get(f"/payments/{p['id']}", headers=ctx.auth(ADMIN, "ADMIN"))).json()
    assert payment["refundedAmount"] == 781_618


async def test_policy_cancelled_edge_cases(ctx):
    svc = ctx.app.state.payment_service
    # capped at the remaining balance
    policy = ctx.upstreams.add()
    p = (await pay(ctx, policy)).json()
    await refund(ctx, p["id"], 1_000_000)
    await svc.on_policy_cancelled(cancelled(policy["id"], 781_618))
    pay_view = (await ctx.client.get(f"/payments/{p['id']}", headers=ctx.auth(ADMIN, "ADMIN"))).json()
    assert pay_view["refundedAmount"] == PREMIUM
    # zero refund (cancelled while unpaid) and a policy without a successful payment: no refund, no error
    await svc.on_policy_cancelled(cancelled(policy["id"], 0))
    await svc.on_policy_cancelled(cancelled(str(uuid.uuid4()), 500))
    assert await count(ctx, RefundRow) == 2


# ---------------------------------------------------------------- outbox relay
async def test_outbox_relay_publishes_pending_events_once(ctx):
    await pay(ctx, ctx.upstreams.add())
    await pay(ctx, ctx.upstreams.add(), token="tok_mock_fail")

    class Capture:
        def __init__(self):
            self.sent = []

        async def publish(self, routing_key, body, message_id, correlation_id):
            self.sent.append((routing_key, body, message_id))

    cap = Capture()
    sessions = async_sessionmaker(ctx.engine, expire_on_commit=False)
    assert await relay_once(sessions, cap, datetime.now(UTC)) == 2
    assert await relay_once(sessions, cap, datetime.now(UTC)) == 0
    assert [s[0] for s in cap.sent] == ["payment.succeeded", "payment.failed"]
    assert await count(ctx, OutboxRow, OutboxRow.published_at.is_(None)) == 0


async def test_failed_publish_keeps_event_pending(ctx):
    await pay(ctx, ctx.upstreams.add())

    class Broken:
        async def publish(self, *a):
            raise ConnectionError("broker down")

    sessions = async_sessionmaker(ctx.engine, expire_on_commit=False)
    with pytest.raises(ConnectionError):
        await relay_once(sessions, Broken(), datetime.now(UTC))
    assert await count(ctx, OutboxRow, OutboxRow.published_at.is_(None)) == 1


# ---------------------------------------------------------------- health / misc
async def test_health(ctx):
    resp = await ctx.client.get("/health")
    assert resp.json() == {"status": "UP", "checks": {"postgres": "UP", "rabbitmq": "DISABLED"}}


async def test_unknown_route_uses_error_shape(ctx):
    resp = await ctx.client.get("/nope")
    assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")
    assert resp.headers["x-correlation-id"]
