---
name: policy-service
description: Build and extend the policy-service (Python 3.14 / FastAPI / SQLAlchemy async + PostgreSQL / Alembic / aio-pika outbox / reportlab PDFs) — purchase from a consumed quote, the policy state machine, activation on payment events, renewals, pro-rata cancellation, schedulers and policy documents. Use when creating, modifying or testing code under services/policy-service/, or as the reference for the Python outbox + idempotent-consumer pattern used by payment, notification and claims.
---

# policy-service skill

Read first: `services/policy-service/CLAUDE.md`, `specs/services/policy-service/{spec,plan,tasks}.md`, `specs/contracts/openapi/policy.yaml`, `specs/contracts/events/asyncapi.yaml`.

## Layout
```
app/main.py            create_app(settings, Deps) — DI + lifespan (seed, RabbitMQ, relay, schedulers)
app/api/routes.py      thin routes → PolicyService
app/services/rules.py  pure rules (state machine, dates, numbers, refunds) — unit-test here
app/services/policy_service.py  purchase / list / get / document / renew / cancel + check_visible
app/services/lifecycle.py       event handlers + scheduled jobs
app/events/bus.py      add_event() (outbox), relay_once(), RecordingPublisher
app/events/rabbit.py   aio-pika publisher/consumers (queues policy.<key>, DLQ)
```

## Patterns
**State change + event in one transaction (BR-15)**
```python
async with self.sessions.begin() as s:
    p = await s.get(PolicyRow, policy_id, with_for_update=True)
    rules.require_transition(p.status, "CANCELLED")      # 409 INVALID_STATE otherwise
    p.status = "CANCELLED"
    add_event(s, now, "PolicyCancelled", "policy.cancelled", p.id, {...})   # outbox row, same TX
```

**Idempotent consumer**
```python
inserted = await s.execute(insert(ProcessedEventRow).values(event_id=..., ...).on_conflict_do_nothing())
if not inserted.rowcount:
    return  # duplicate delivery
```

**Errors** — raise `AppError(status, CODE, message)` or helpers in `app/core/errors.py`; the handler renders `{code, message, details?, correlationId}`.

**Visibility** — always load through `_load_visible()` / `check_visible()`: CUSTOMER other → 404 `POLICY_NOT_FOUND`, AGENT out of scope → 403, ADMIN all.

**Time** — use the injected `clock()`; tests move it (`ctx.clock.advance(hours=25)`).

## Recipe: add an endpoint
1. Add it to `policy.yaml` (contract first).
2. Pydantic request/response model in `app/schemas/policy.py` (`extra="forbid"` on requests).
3. Logic + authorization in `policy_service.py`; pure parts in `rules.py`.
4. Thin route in `app/api/routes.py` with `User`/`Service` dependency.
5. Integration test in `tests/integration/test_policies.py` with `assert_contract(resp)`; tick `tasks.md`.

## Recipe: add a test
```python
async def test_cancel_pending_has_no_refund(ctx):
    resp, _ = await buy(ctx)                       # stub quote → PENDING_PAYMENT policy
    pid = resp.json()["id"]
    r = await ctx.client.post(f"/policies/{pid}/cancel", json={"reason": "x"},
                              headers=ctx.auth(CUSTOMER_A, "CUSTOMER"))
    assert r.status_code == 200
    ev = (await outbox(ctx, "PolicyCancelled"))[0]["data"]
    assert ev["refundAmount"] == 0
```
Events: drive handlers with `await ctx.lifecycle.handle("payment.succeeded", envelope)`; check publishing with `relay_once(..., ctx.publisher, ...)` and `ctx.publisher.messages`.

## Checklist before finishing
- [ ] `pytest --cov=app` green on real Postgres, coverage ≥ 70%
- [ ] `ruff check . && ruff format --check . && mypy app && pip-audit -r requirements.txt`
- [ ] Contract / spec / tasks updated; no secrets; LF line endings
