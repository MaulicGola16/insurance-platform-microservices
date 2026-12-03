"""HTTP + event tests on real PostgreSQL: acceptance criteria AC1-AC8 and the error table."""

import asyncio
import uuid
from datetime import date, timedelta

import pytest
from openapi_core import OpenAPI
from openapi_core.testing import MockRequest, MockResponse
from sqlalchemy import select, text

from app.events.bus import relay_once
from app.models.policy import OutboxEventRow, PolicyRow
from tests.conftest import (
    ADMIN,
    AGENT_1,
    AGENT_2,
    CUSTOMER_A,
    CUSTOMER_B,
    GOLD_PLAN,
    LIFE_PLAN,
    SERVICE_DIR,
)

SPEC = OpenAPI.from_file_path(str(SERVICE_DIR.parents[1] / "specs" / "contracts" / "openapi" / "policy.yaml"))


def assert_contract(resp):
    req = MockRequest("http://localhost:8081", resp.request.method.lower(), resp.request.url.path)
    ctype = resp.headers.get("content-type", "application/json").split(";")[0]
    SPEC.validate_response(req, MockResponse(resp.content, status_code=resp.status_code, content_type=ctype))


async def buy(ctx, customer=CUSTOMER_A, role="CUSTOMER", body=None, **quote_kw):
    qid = ctx.upstreams.add_quote(**quote_kw)
    headers = ctx.auth(
        customer, role, **({"agentId": AGENT_1} if customer == CUSTOMER_A and role == "CUSTOMER" else {})
    )
    return await ctx.client.post("/policies", json=body or {"quoteId": qid}, headers=headers), qid


async def outbox(ctx, event_type=None):
    async with ctx.engine.connect() as conn:
        stmt = select(OutboxEventRow.payload).order_by(OutboxEventRow.created_at)
        if event_type:
            stmt = stmt.where(OutboxEventRow.event_type == event_type)
        return [r[0] for r in (await conn.execute(stmt)).all()]


async def pay(ctx, policy_id, amount=1_076_569, event_id=None):
    envelope = {
        "eventId": str(event_id or uuid.uuid4()),
        "eventType": "PaymentSucceeded",
        "data": {"policyId": str(policy_id), "amount": amount},
    }
    await ctx.lifecycle.handle("payment.succeeded", envelope)


async def active_policy(ctx, start: date | None = None):
    """Buys + pays; optionally rewinds the term so it starts on `start`."""
    resp, _ = await buy(ctx)
    pid = resp.json()["id"]
    await pay(ctx, pid)
    if start is not None:
        from app.services.rules import end_date

        async with ctx.engine.begin() as conn:
            await conn.execute(
                text("UPDATE policies SET start_date=:s, end_date=:e WHERE id=:id"),
                {"s": start, "e": end_date(start, 12), "id": uuid.UUID(pid)},
            )
    return pid


# ---------------------------------------------------------------- purchase
async def test_ac1_purchase_creates_pending_policy_and_outbox_event(ctx):
    resp, qid = await buy(ctx)
    assert resp.status_code == 201, resp.text
    assert_contract(resp)
    p = resp.json()
    assert (p["status"], p["premiumAmount"], p["sumInsured"], p["quoteId"]) == (
        "PENDING_PAYMENT",
        1_076_569,
        50_000_000,
        qid,
    )
    assert (p["customerId"], p["agentId"]) == (CUSTOMER_A, AGENT_1)  # agentId from the JWT claim
    assert p["paymentDueBy"].startswith("2026-06-16T10:00:00")
    events = await outbox(ctx, "PolicyPurchased")
    assert len(events) == 1 and events[0]["data"]["premiumAmount"] == 1_076_569
    assert events[0]["producer"] == "policy-service"


async def test_ac2_same_quote_twice_is_quote_used(ctx):
    _, qid = await buy(ctx)
    again = await ctx.client.post(
        "/policies", json={"quoteId": qid}, headers=ctx.auth(CUSTOMER_A, "CUSTOMER")
    )
    assert (again.status_code, again.json()["code"]) == (409, "QUOTE_USED")


@pytest.mark.parametrize(
    ("setup", "status", "code"),
    [
        ("missing", 404, "QUOTE_EXPIRED"),
        ("other_owner", 403, "FORBIDDEN"),
        ("quote_down", 503, "DEPENDENCY_UNAVAILABLE"),
    ],
)
async def test_purchase_quote_errors(ctx, setup, status, code):
    qid = str(uuid.uuid4())
    if setup == "other_owner":
        qid = ctx.upstreams.add_quote(customer=CUSTOMER_B)
    if setup == "quote_down":
        qid = ctx.upstreams.add_quote()
        ctx.upstreams.quote_down = True
    resp = await ctx.client.post("/policies", json={"quoteId": qid}, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert (resp.status_code, resp.json()["code"]) == (status, code)


async def test_ineligible_cover_is_refused_before_the_quote_is_consumed(ctx):
    reason = {"code": "KYC_REQUIRED", "message": "Cover above ₹1,00,000 needs verified KYC"}
    ctx.upstreams.ineligible[CUSTOMER_A] = [reason]
    resp, qid = await buy(ctx, si=50_000_000)
    assert (resp.status_code, resp.json()["code"]) == (422, "NOT_ELIGIBLE")
    assert resp.json()["details"] == [{"field": "KYC_REQUIRED", "issue": reason["message"]}]
    assert_contract(resp)
    assert ctx.upstreams.quotes[qid]["status"] == "ACTIVE"  # still usable after KYC
    assert ctx.upstreams.kyc_requests[-1] == {
        "customer": CUSTOMER_A, "productType": "HEALTH", "sumInsured": "50000000", "age": "40", "quoteId": qid
    }
    del ctx.upstreams.ineligible[CUSTOMER_A]
    ok = await ctx.client.post("/policies", json={"quoteId": qid}, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert ok.status_code == 201


async def test_eligibility_fails_closed_when_kyc_is_down(ctx):
    ctx.upstreams.kyc_down = True
    resp, qid = await buy(ctx)
    assert (resp.status_code, resp.json()["code"]) == (503, "DEPENDENCY_UNAVAILABLE")
    assert ctx.upstreams.quotes[qid]["status"] == "ACTIVE"


async def test_agent_purchase_checks_the_customers_eligibility(ctx):
    ctx.upstreams.ineligible[CUSTOMER_A] = [{"code": "AGE_MISMATCH", "message": "Quoted age differs"}]
    qid = ctx.upstreams.add_quote()
    resp = await ctx.client.post(
        "/policies", json={"quoteId": qid, "customerId": CUSTOMER_A}, headers=ctx.auth(AGENT_1, "AGENT")
    )
    assert (resp.status_code, resp.json()["code"]) == (422, "NOT_ELIGIBLE")
    assert ctx.upstreams.kyc_requests[-1]["customer"] == CUSTOMER_A


async def test_life_requires_nominee_and_quote_is_not_consumed(ctx):
    qid = ctx.upstreams.add_quote(plan=LIFE_PLAN, product="LIFE", total=892_080, si=1_000_000_000)
    resp = await ctx.client.post("/policies", json={"quoteId": qid}, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert (resp.status_code, resp.json()["code"]) == (400, "VALIDATION_ERROR")
    assert ctx.upstreams.quotes[qid]["status"] == "ACTIVE"  # still usable
    ok = await ctx.client.post(
        "/policies",
        json={"quoteId": qid, "nominee": {"name": "Meera", "relationship": "Spouse"}},
        headers=ctx.auth(CUSTOMER_A, "CUSTOMER"),
    )
    assert ok.status_code == 201
    assert ok.json()["nominee"] == {"name": "Meera", "relationship": "Spouse"}


async def test_agent_buys_for_assigned_customer_only(ctx):
    qid = ctx.upstreams.add_quote()
    ok = await ctx.client.post(
        "/policies", json={"quoteId": qid, "customerId": CUSTOMER_A}, headers=ctx.auth(AGENT_1, "AGENT")
    )
    assert ok.status_code == 201
    assert (ok.json()["customerId"], ok.json()["agentId"]) == (CUSTOMER_A, AGENT_1)
    qid2 = ctx.upstreams.add_quote()
    not_assigned = await ctx.client.post(
        "/policies", json={"quoteId": qid2, "customerId": CUSTOMER_B}, headers=ctx.auth(AGENT_1, "AGENT")
    )
    no_customer = await ctx.client.post(
        "/policies", json={"quoteId": qid2}, headers=ctx.auth(AGENT_1, "AGENT")
    )
    admin = await ctx.client.post("/policies", json={"quoteId": qid2}, headers=ctx.auth(ADMIN, "ADMIN"))
    other = await ctx.client.post(
        "/policies",
        json={"quoteId": qid2, "customerId": CUSTOMER_B},
        headers=ctx.auth(CUSTOMER_A, "CUSTOMER"),
    )
    assert [r.status_code for r in (not_assigned, no_customer, admin, other)] == [403, 400, 403, 403]


async def test_auth_and_validation(ctx):
    none = await ctx.client.post("/policies", json={"quoteId": str(uuid.uuid4())})
    bad = await ctx.client.post("/policies", json={"quoteId": "x"}, headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    extra = await ctx.client.post(
        "/policies",
        json={"quoteId": str(uuid.uuid4()), "premium": 1},
        headers=ctx.auth(CUSTOMER_A, "CUSTOMER"),
    )
    svc = await ctx.client.get("/policies", headers=ctx.service)
    junk = await ctx.client.get("/policies", headers={"Authorization": "Bearer junk"})
    assert [r.status_code for r in (none, bad, extra, svc, junk)] == [401, 400, 400, 403, 401]
    assert none.json()["code"] == "UNAUTHENTICATED"


# ---------------------------------------------------------------- activation (BR-6..BR-8)
async def test_ac3_payment_activates_once_issues_number_and_pdf(ctx):
    resp, _ = await buy(ctx)
    pid = resp.json()["id"]
    event_id = uuid.uuid4()
    await pay(ctx, pid, event_id=event_id)
    await pay(ctx, pid, event_id=event_id)  # duplicate delivery
    p = (await ctx.client.get(f"/policies/{pid}", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))).json()
    assert p["status"] == "ACTIVE"
    assert p["policyNumber"].startswith("POL-HEALTH-2026-")
    assert (p["startDate"], p["endDate"]) == ("2026-06-15", "2027-06-14")
    assert p["documentUrl"] == f"/policies/{pid}/document" and p["paymentDueBy"] is None
    assert len(await outbox(ctx, "PolicyIssued")) == 1
    doc = await ctx.client.get(f"/policies/{pid}/document", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert doc.status_code == 200
    assert doc.headers["content-type"] == "application/pdf"
    assert doc.content.startswith(b"%PDF")


async def test_late_or_wrong_amount_payment_changes_nothing(ctx):
    resp, _ = await buy(ctx)
    pid = resp.json()["id"]
    await pay(ctx, pid, amount=1)  # BR-8 amount mismatch
    await ctx.client.post(
        f"/policies/{pid}/cancel",
        json={"reason": "changed my mind"},
        headers=ctx.auth(CUSTOMER_A, "CUSTOMER"),
    )
    await pay(ctx, pid)  # late payment for a cancelled policy
    p = (await ctx.client.get(f"/policies/{pid}", headers=ctx.auth(ADMIN, "ADMIN"))).json()
    assert p["status"] == "CANCELLED" and p["policyNumber"] is None
    await pay(ctx, uuid.uuid4())  # unknown policy: ignored


async def test_three_payment_failures_cancel(ctx):
    resp, _ = await buy(ctx)
    pid = resp.json()["id"]
    for _ in range(3):
        await ctx.lifecycle.handle(
            "payment.failed", {"eventId": str(uuid.uuid4()), "data": {"policyId": pid}}
        )
    p = (await ctx.client.get(f"/policies/{pid}", headers=ctx.auth(ADMIN, "ADMIN"))).json()
    assert (p["status"], p["cancellationReason"]) == ("CANCELLED", "PAYMENT_FAILED")
    cancelled = await outbox(ctx, "PolicyCancelled")
    assert cancelled[0]["data"]["reason"] == "PAYMENT_FAILED"


async def test_refund_processed_is_recorded_once(ctx):
    pid = await active_policy(ctx)
    env = {
        "eventId": str(uuid.uuid4()),
        "data": {"refundId": str(uuid.uuid4()), "policyId": pid, "amount": 1000},
    }
    await ctx.lifecycle.handle("payment.refund_processed", env)
    await ctx.lifecycle.handle("payment.refund_processed", env)
    await ctx.lifecycle.handle("unknown.event", env)
    async with ctx.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM policy_refund"))).scalar_one() == 1


async def test_document_not_ready(ctx):
    resp, _ = await buy(ctx)
    r = await ctx.client.get(
        f"/policies/{resp.json()['id']}/document", headers=ctx.auth(CUSTOMER_A, "CUSTOMER")
    )
    assert (r.status_code, r.json()["code"]) == (409, "DOCUMENT_NOT_READY")


async def test_missing_pdf_is_regenerated_by_job(ctx):
    pid = await active_policy(ctx)
    async with ctx.engine.begin() as conn:
        await conn.execute(text("UPDATE policies SET document_path = NULL"))
    assert await ctx.lifecycle.generate_missing_documents() == 1
    doc = await ctx.client.get(f"/policies/{pid}/document", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert doc.status_code == 200


# ---------------------------------------------------------------- schedulers (BR-12)
async def test_ac4_unpaid_timeout_cancels_after_24h(ctx):
    await buy(ctx)
    ctx.clock.advance(hours=23)
    assert await ctx.lifecycle.cancel_unpaid() == 0
    ctx.clock.advance(hours=2)
    assert await ctx.lifecycle.cancel_unpaid() == 1
    ev = (await outbox(ctx, "PolicyCancelled"))[0]["data"]
    assert (ev["reason"], ev["refundAmount"], ev["previousStatus"]) == (
        "UNPAID_TIMEOUT",
        0,
        "PENDING_PAYMENT",
    )


async def test_ac6_reminder_sent_once_per_offset(ctx):
    pid = await active_policy(ctx)
    async with ctx.engine.begin() as conn:
        await conn.execute(text("UPDATE policies SET end_date = :d"), {"d": date(2026, 6, 22)})  # 7 days away
    assert await ctx.lifecycle.send_renewal_reminders() == 1
    assert await ctx.lifecycle.send_renewal_reminders() == 0
    ev = await outbox(ctx, "PolicyRenewalDue")
    assert len(ev) == 1 and ev[0]["data"]["daysUntilExpiry"] == 7 and ev[0]["data"]["policyId"] == pid


async def test_expiry_after_grace(ctx):
    pid = await active_policy(ctx, start=date(2025, 5, 1))  # ended 2026-04-30
    ctx.clock.now = ctx.clock.now.replace(year=2026, month=5, day=15)  # within grace
    assert await ctx.lifecycle.expire_policies() == 0
    ctx.clock.now = ctx.clock.now.replace(day=16)
    assert await ctx.lifecycle.expire_policies() == 1
    p = (await ctx.client.get(f"/policies/{pid}", headers=ctx.auth(ADMIN, "ADMIN"))).json()
    assert p["status"] == "EXPIRED"


# ---------------------------------------------------------------- cancellation (BR-11)
async def test_ac5_cancel_on_day_100_refunds_pro_rata(ctx):
    start = date(2026, 3, 8)  # 2026-06-15 is day 100 of a 365-day term
    pid = await active_policy(ctx, start=start)
    resp = await ctx.client.post(
        f"/policies/{pid}/cancel", json={"reason": "moving abroad"}, headers=ctx.auth(CUSTOMER_A, "CUSTOMER")
    )
    assert resp.status_code == 200
    assert_contract(resp)
    assert resp.json()["status"] == "CANCELLED"
    ev = (await outbox(ctx, "PolicyCancelled"))[0]["data"]
    assert (ev["refundAmount"], ev["reason"], ev["previousStatus"]) == (781_618, "CUSTOMER_REQUEST", "ACTIVE")


async def test_cancel_rules(ctx):
    pid = await active_policy(ctx)
    agent = await ctx.client.post(
        f"/policies/{pid}/cancel", json={"reason": "x"}, headers=ctx.auth(AGENT_1, "AGENT")
    )
    other = await ctx.client.post(
        f"/policies/{pid}/cancel", json={"reason": "x"}, headers=ctx.auth(CUSTOMER_B, "CUSTOMER")
    )
    admin = await ctx.client.post(
        f"/policies/{pid}/cancel", json={"reason": "fraud"}, headers=ctx.auth(ADMIN, "ADMIN")
    )
    again = await ctx.client.post(
        f"/policies/{pid}/cancel", json={"reason": "x"}, headers=ctx.auth(ADMIN, "ADMIN")
    )
    missing = await ctx.client.post(
        f"/policies/{uuid.uuid4()}/cancel", json={"reason": "x"}, headers=ctx.auth(ADMIN, "ADMIN")
    )
    no_reason = await ctx.client.post(f"/policies/{pid}/cancel", json={}, headers=ctx.auth(ADMIN, "ADMIN"))
    assert [r.status_code for r in (agent, other, admin, again, missing, no_reason)] == [
        403,
        404,
        200,
        409,
        404,
        400,
    ]
    assert again.json()["code"] == "INVALID_STATE"
    assert (await outbox(ctx, "PolicyCancelled"))[0]["data"]["reason"] == "ADMIN"


# ---------------------------------------------------------------- renewal (BR-10)
async def test_ac7_renewal_outside_window(ctx):
    pid = await active_policy(ctx)  # ends 2027-06-14
    qid = ctx.upstreams.add_quote(customer=CUSTOMER_A)
    resp = await ctx.client.post(
        f"/policies/{pid}/renew", json={"quoteId": qid}, headers=ctx.auth(CUSTOMER_A, "CUSTOMER")
    )
    assert (resp.status_code, resp.json()["code"]) == (422, "NOT_RENEWABLE")


async def test_renewal_happy_path_and_rules(ctx):
    pid = await active_policy(ctx, start=date(2025, 7, 1))  # ends 2026-06-30, today 2026-06-15
    wrong_plan = ctx.upstreams.add_quote(customer=CUSTOMER_A, plan=GOLD_PLAN)
    mismatch = await ctx.client.post(
        f"/policies/{pid}/renew", json={"quoteId": wrong_plan}, headers=ctx.auth(CUSTOMER_A, "CUSTOMER")
    )
    assert (mismatch.status_code, mismatch.json()["code"]) == (422, "PLAN_MISMATCH")
    assert ctx.upstreams.quotes[wrong_plan]["status"] == "ACTIVE"  # checked before consuming

    qid = ctx.upstreams.add_quote(customer=CUSTOMER_A)
    resp = await ctx.client.post(
        f"/policies/{pid}/renew", json={"quoteId": qid}, headers=ctx.auth(CUSTOMER_A, "CUSTOMER")
    )
    assert resp.status_code == 201
    assert_contract(resp)
    renewal = resp.json()
    assert (renewal["previousPolicyId"], renewal["status"]) == (pid, "PENDING_PAYMENT")

    second = await ctx.client.post(
        f"/policies/{pid}/renew",
        json={"quoteId": ctx.upstreams.add_quote()},
        headers=ctx.auth(CUSTOMER_A, "CUSTOMER"),
    )
    assert second.json()["code"] == "NOT_RENEWABLE"
    admin = await ctx.client.post(
        f"/policies/{pid}/renew", json={"quoteId": qid}, headers=ctx.auth(ADMIN, "ADMIN")
    )
    assert admin.status_code == 403

    await pay(ctx, renewal["id"])  # renewal starts the day after the previous term ends
    r = (await ctx.client.get(f"/policies/{renewal['id']}", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))).json()
    assert (r["startDate"], r["endDate"]) == ("2026-07-01", "2027-06-30")


# ---------------------------------------------------------------- visibility (BR-13, rule 6)
async def test_ac8_visibility(ctx):
    resp, _ = await buy(ctx)  # A's policy, agent AGENT_1
    pid = resp.json()["id"]
    b = await ctx.client.get(f"/policies/{pid}", headers=ctx.auth(CUSTOMER_B, "CUSTOMER"))
    assert (b.status_code, b.json()["code"]) == (404, "POLICY_NOT_FOUND")  # constitution rule 6
    assert (await ctx.client.get(f"/policies/{pid}", headers=ctx.auth(AGENT_2, "AGENT"))).status_code == 403
    assert (await ctx.client.get(f"/policies/{pid}", headers=ctx.auth(AGENT_1, "AGENT"))).status_code == 200
    assert (await ctx.client.get(f"/policies/{pid}", headers=ctx.auth(ADMIN, "ADMIN"))).status_code == 200

    b_list = await ctx.client.get(
        f"/policies?customerId={CUSTOMER_A}", headers=ctx.auth(CUSTOMER_B, "CUSTOMER")
    )
    assert b_list.json()["items"] == []
    a_list = await ctx.client.get(
        "/policies?status=PENDING_PAYMENT&productType=HEALTH", headers=ctx.auth(CUSTOMER_A, "CUSTOMER")
    )
    assert_contract(a_list)
    assert a_list.json()["total"] == 1
    agent2 = await ctx.client.get("/policies", headers=ctx.auth(AGENT_2, "AGENT"))
    admin = await ctx.client.get(f"/policies?customerId={CUSTOMER_A}", headers=ctx.auth(ADMIN, "ADMIN"))
    assert (agent2.json()["total"], admin.json()["total"]) == (0, 1)


async def test_internal_endpoint_requires_service_token(ctx):
    resp, _ = await buy(ctx)
    pid = resp.json()["id"]
    ok = await ctx.client.get(f"/internal/policies/{pid}", headers=ctx.service)
    assert ok.status_code == 200 and ok.json()["premiumAmount"] == 1_076_569
    user = await ctx.client.get(f"/internal/policies/{pid}", headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    missing = await ctx.client.get(f"/internal/policies/{uuid.uuid4()}", headers=ctx.service)
    assert (user.status_code, missing.status_code) == (403, 404)


# ---------------------------------------------------------------- outbox relay
async def test_relay_publishes_and_marks_rows(ctx):
    await buy(ctx)
    assert await relay_once(ctx.app.state.sessions, ctx.publisher, ctx.clock) == 1
    assert await relay_once(ctx.app.state.sessions, ctx.publisher, ctx.clock) == 0
    key, env = ctx.publisher.messages[0]
    assert key == "policy.purchased" and env["eventType"] == "PolicyPurchased"


async def test_relay_failure_keeps_rows_for_retry(ctx):
    await buy(ctx)
    ctx.publisher.fail = True
    with pytest.raises(ConnectionError):
        await relay_once(ctx.app.state.sessions, ctx.publisher, ctx.clock)
    ctx.publisher.fail = False
    assert await relay_once(ctx.app.state.sessions, ctx.publisher, ctx.clock) == 1


async def test_concurrent_activation_assigns_one_number(ctx):
    resp, _ = await buy(ctx)
    pid = resp.json()["id"]
    await asyncio.gather(*(pay(ctx, pid) for _ in range(4)))
    async with ctx.engine.connect() as conn:
        numbers = (await conn.execute(select(PolicyRow.policy_number))).scalars().all()
    assert len([n for n in numbers if n]) == 1
    assert len(await outbox(ctx, "PolicyIssued")) == 1


# ---------------------------------------------------------------- misc
async def test_health_and_unknown_route(ctx):
    h = await ctx.client.get("/health")
    checks = {"db": "UP", "rabbit": "DISABLED", "storage": "UP", "storageBackend": "LOCAL"}
    assert h.json() == {"status": "UP", "checks": checks}
    nope = await ctx.client.get("/nope")
    assert (nope.status_code, nope.json()["code"]) == (404, "NOT_FOUND")


async def test_seed_is_idempotent(ctx):
    from app.seed import seed

    sessions = ctx.app.state.sessions
    assert await seed(sessions, ctx.clock) == 3
    assert await seed(sessions, ctx.clock) == 0
    async with ctx.engine.connect() as conn:
        rows = (await conn.execute(text("SELECT status, policy_number FROM policies ORDER BY id"))).all()
    assert sorted(r[0] for r in rows) == ["ACTIVE", "CANCELLED", "PENDING_PAYMENT"]
    assert any(r[1] and r[1].startswith("POL-HEALTH-") for r in rows)
    assert await ctx.lifecycle.generate_missing_documents() == 1


async def test_dates_never_before_today(ctx):
    pid = await active_policy(ctx)
    p = (await ctx.client.get(f"/policies/{pid}", headers=ctx.auth(ADMIN, "ADMIN"))).json()
    assert date.fromisoformat(p["startDate"]) == ctx.clock.now.date()
    assert date.fromisoformat(p["endDate"]) - date.fromisoformat(p["startDate"]) == timedelta(days=364)
