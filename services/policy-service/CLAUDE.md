# policy-service

System of record for policies: buy from a consumed quote, activate on payment, issue policy number + PDF, renew, cancel (pro-rata), expire, publish lifecycle events.

**Port** 8081 · **DB** PostgreSQL `policy_db` (Alembic) · **Stack** Python 3.14, FastAPI, SQLAlchemy 2 async + asyncpg, aio-pika, reportlab (ADR-0004) · Reference patterns: `services/quote-service`

Before coding: read `specs/services/policy-service/{spec,plan,tasks}.md`, `specs/contracts/openapi/policy.yaml`, `asyncapi.yaml`. Conventions: root `CLAUDE.md`. Skill: `.claude/skills/policy-service/SKILL.md`.

## Commands
```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # bin/ on Linux
alembic upgrade head                                   # needs DATABASE_URL
uvicorn app.main:app_from_env --factory --reload --port 8081
python -m app.seed                                     # 3 demo policies (idempotent)
pytest --cov=app                                       # real Postgres (auto initdb cluster or TEST_DATABASE_URL); gate 70%
ruff check . && ruff format --check . && mypy app && pip-audit -r requirements.txt
```

## Endpoints ([policy.yaml](../../specs/contracts/openapi/policy.yaml))
| Method | Path | Roles |
|---|---|---|
| POST | `/policies` | CUSTOMER, AGENT (with `customerId`) |
| GET | `/policies` | CUSTOMER own · AGENT `agentId = sub` · ADMIN all |
| GET | `/policies/{id}` · `/policies/{id}/document` | owner, assigned AGENT, ADMIN |
| POST | `/policies/{id}/renew` | owner, assigned AGENT |
| POST | `/policies/{id}/cancel` | owner CUSTOMER, ADMIN |
| GET | `/internal/policies/{id}` | SERVICE token (payment, claims) |
| GET | `/health` | public → `{status, checks: {db, rabbit}}` |

## Events
- **Publishes (outbox → relay every 1 s):** `policy.purchased`, `policy.issued`, `policy.cancelled`, `policy.renewal_due`
- **Consumes:** `payment.succeeded` (activate), `payment.failed` (count), `payment.refund_processed` (record). Queues `policy.<routing key>` + `<queue>.dlq` (ADR-0003). 3 attempts, then DLQ.

## Sync dependencies
- quote-service `POST /internal/quotes/{id}/consume` (SERVICE token, **no retry**); `GET /quotes/{id}` (caller token: renewal plan check + LIFE nominee pre-check)
- auth-service `GET /auth/users/{id}` (caller AGENT token → assignment), `POST /internal/token` (cached), JWKS

## Rules most likely to be gotten wrong
- **BR-1** Premium/sum insured/plan/term are a **snapshot** of the consumed quote. Never recompute.
- **BR-5** Transitions only via `app/services/rules.py` (`require_transition`); else 409 `INVALID_STATE`.
- **BR-6** `endDate = add_months(start, term) − 1 day`; renewal start = `max(today, previous.endDate + 1)`.
- **BR-7** `POL-<TYPE>-<YYYY>-<NNNNNN>` from sequence `policy_number_seq`, assigned on activation only.
- **BR-8** PaymentSucceeded for a non-PENDING policy or wrong amount → log, **no state change**.
- **BR-11** Refund = `premium * unused // termDays`; day 100 of 365 on 1,076,569 → 781,618; after endDate → 0.
- **BR-15** State change + `add_event()` in the **same** session/transaction. Never publish from business code.
- **Rule 6** CUSTOMER asking for someone else's policy → 404 `POLICY_NOT_FOUND`; AGENT out of scope → 403.

## Gotchas
- Inject the clock (`Deps(clock=...)`); never call `datetime.now()` in business code.
- Consumers: `processed_event` insert (ON CONFLICT DO NOTHING) first in the same TX; 0 rows → duplicate, return.
- Activation/cancel load the row `with_for_update=True`.
- PDF is generated **after commit** into `DOCUMENTS_DIR` (`/data/policy-documents`, own volume); file name from `policyNumber` only; `generate_missing_documents()` retries.
- Schedulers run as asyncio tasks only in a real deployment (`Deps.engine is None`); tests call `lifecycle.cancel_unpaid()` etc. directly. Reminders/expiry run hourly — idempotent via `renewal_reminder` PK.
- Tests never need RabbitMQ: `RecordingPublisher` + `lifecycle.handle(routing_key, envelope)`.
- Windows: never pipe `pg_ctl` output (the server inherits the handle → hang); stop local servers with `taskkill /T`.
