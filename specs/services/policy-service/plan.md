# policy-service — Plan (Python, ADR-0004)

## Stack & libraries
| Concern | Choice |
|---|---|
| Runtime | Python 3.14 (local + `python:3.14.7-slim` image); deps pinned, resolved with `pip --uploaded-prior-to 2026-11-17` |
| Web | FastAPI 0.163, Starlette 1.10, Uvicorn 0.54 (`uvicorn app.main:app_from_env --factory`) |
| Validation | Pydantic 2.14 (`extra="forbid"` on requests), pydantic-settings 2.16 |
| Persistence | SQLAlchemy 2.1 async + asyncpg 0.32; Alembic 1.20 (`alembic upgrade head` at container start) |
| Messaging | aio-pika 10.2 (RabbitMQ) behind an `EventPublisher` protocol; transactional outbox + relay task |
| HTTP clients | httpx 0.28 (2 s timeout); service token cached; consume never retried |
| JWT | PyJWT 2.15 + cryptography, `PyJWKClient` behind a `KeyResolver` protocol |
| PDF | reportlab 5.1 (BSD) — fpdf2 rejected (LGPL, dependency policy) |
| Logging | structlog 26 JSON + pure-ASGI correlation-id middleware |
| Tests | pytest 9, pytest-asyncio 1.5, pytest-cov; real PostgreSQL (throwaway `initdb`/`pg_ctl` cluster or `TEST_DATABASE_URL`); `httpx.MockTransport` stubs for quote/auth; `RecordingPublisher`; openapi-core validates responses against `policy.yaml` |
| Lint | ruff (incl. bandit `S`), ruff format, mypy (`disallow_untyped_defs`), pip-audit |

## Folder layout
```
services/policy-service/
├── app/
│   ├── main.py            # create_app(settings, deps) + lifespan: seed, RabbitMQ, relay, schedulers
│   ├── seed.py            # `python -m app.seed` demo policies
│   ├── api/routes.py      # all routes (thin)
│   ├── core/              # config, errors, logging (correlation id), security (JWT, require_user/require_service)
│   ├── models/policy.py   # SQLAlchemy models
│   ├── schemas/policy.py  # Pydantic request/response models
│   ├── services/          # rules.py (pure), policy_service.py, lifecycle.py, clients.py, documents.py
│   └── events/            # bus.py (outbox writer, relay, RecordingPublisher), rabbit.py (aio-pika)
├── alembic/versions/0001_init.py
├── tests/{unit,integration}/ + conftest.py
├── Dockerfile · requirements.txt · requirements-dev.txt · pyproject.toml · .env.example
```

## Data design (PostgreSQL `policy_db`, Alembic 0001)
- **policies** — snapshot columns from the quote, status CHECK, `payment_due_by`, `document_path`, cancellation fields; indexes `(customer_id,status)`, `(agent_id,status)`, `(status,payment_due_by)`, `(status,end_date)`; partial unique `(previous_policy_id) WHERE status IN ('PENDING_PAYMENT','ACTIVE')` (one live renewal).
- **policy_number_seq** `START 1 MAXVALUE 999999`.
- **outbox_event** (jsonb envelope, `published_at`), **processed_event** (consumer dedupe), **renewal_reminder** PK `(policy_id, days_before)`, **policy_refund**.

## Key flows
- **Purchase:** resolve buyer (CUSTOMER self; AGENT → `customerId` + auth assignment check; ADMIN 403) → if no nominee, peek `GET /quotes/{id}` with caller token and reject LIFE (400) *before* consuming → `POST /internal/quotes/{id}/consume` (SERVICE token, no retry) → one TX: insert PENDING_PAYMENT policy (`payment_due_by = now + 24 h`) + outbox `PolicyPurchased`.
- **PaymentSucceeded:** TX: dedupe eventId → lock row → BR-8 checks → start/end dates, `nextval` policy number, ACTIVE, outbox `PolicyIssued`. After commit: PDF → `DOCUMENTS_DIR/<policyNumber>.pdf`, `document_path` set; failures retried by the sweep.
- **PaymentFailed:** dedupe → `failed_payment_count++` → 3rd → cancel `PAYMENT_FAILED`. **RefundProcessed:** dedupe → insert `policy_refund`.
- **Renewal:** visible + ACTIVE + window (end−30 … end+15) + no live renewal → plan check via `GET /quotes/{id}` → consume → new PENDING_PAYMENT policy with `previous_policy_id` (partial unique index closes the race).
- **Cancel:** owner CUSTOMER or ADMIN, row lock, refund = pro-rata for ACTIVE else 0, outbox `PolicyCancelled`.
- **Schedulers (asyncio tasks, injectable clock):** every 5 min: unpaid timeout + missing PDFs; hourly (idempotent): renewal reminders 30/7/1 and expiry after end+15.
- **Outbox relay:** every 1 s, `FOR UPDATE SKIP LOCKED` batch of 100 → publish persistent to `insurance.events` → mark published; failure rolls back the batch (at-least-once).

## Security
JWT RS256 via JWKS (`iss`, `aud`, `exp`, 30 s leeway); `require_user` (CUSTOMER/AGENT/ADMIN) and `require_service` (SERVICE) dependencies; visibility in `policy_service.check_visible` (constitution rule 6: other customer → 404). Pydantic `extra="forbid"`; PDF path from validated policy number only; document reads confined to `DOCUMENTS_DIR`.

## Configuration
| Variable | Example (dummy) | Purpose |
|---|---|---|
| DATABASE_URL | postgresql+asyncpg://policy_svc:changeme-policy@localhost:5432/policy_db | PG |
| RABBITMQ_URL | amqp://insurance:changeme-local@localhost:5672/ | broker (empty = disabled) |
| AUTH_SERVICE_URL / QUOTE_SERVICE_URL | http://localhost:3001 / http://localhost:8001 | sync calls |
| AUTH_JWKS_URL, JWT_ISSUER, JWT_AUDIENCE | …/.well-known/jwks.json, insurance-auth, insurance-platform | JWT |
| SERVICE_CLIENT_ID / SERVICE_CLIENT_SECRET | policy-service / changeme-policy-client | client credentials |
| DOCUMENTS_DIR | /data/policy-documents | PDF volume |
| UNPAID_TIMEOUT_HOURS / GRACE_DAYS | 24 / 15 | BR-4, BR-10 |
| SEED_ON_START | true (local) | demo data |

## Testing
56 tests (unit rules + integration AC1–AC8, error table, relay, concurrency, seed) on real PostgreSQL; 91% coverage; gate 70%.
