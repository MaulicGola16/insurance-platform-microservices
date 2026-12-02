# ADR-0004: Python + FastAPI for every backend service, PostgreSQL as the only database

- **Status:** Accepted — supersedes the language table in ADR-0001 and the datastore table in ADR-0002
- **Date:** 2026-12-01

## Context
The project owner wants one backend stack (Python + FastAPI) and React for the frontends, so the platform is easier to learn, run and maintain. There is no real data and no AI/LLM API: everything runs on locally generated dummy data. Java (policy, payment) and Node.js (auth, gateway, catalog) would mean three toolchains; no JDK is installed on the dev machine.

## Decision
| Service | Stack | Database |
|---|---|---|
| api-gateway | Python 3.14, FastAPI + httpx reverse proxy | – (Redis DB 1: rate-limit counters) |
| auth-service | Python 3.14, FastAPI | PostgreSQL `auth_db` |
| catalog-service | Python 3.14, FastAPI | PostgreSQL `catalog_db` (plans/rules as JSONB) |
| quote-service | Python 3.14, FastAPI | PostgreSQL `quote_db` (+ Redis DB 0 for 30-min quotes) |
| policy-service | Python 3.14, FastAPI + aio-pika | PostgreSQL `policy_db` |
| payment-service | Python 3.14, FastAPI + aio-pika | PostgreSQL `payment_db` |
| notification-service | Python 3.14, FastAPI + aio-pika worker | PostgreSQL `notification_db` |
| claims-service | Python 3.14, FastAPI + aio-pika | PostgreSQL `claims_db` |
| customer-portal, admin-portal | React + TypeScript (Vite) | – |

Unchanged: database-per-service (one PostgreSQL server, one database + user per service), REST contracts in `specs/contracts/openapi`, events on RabbitMQ (ADR-0003) with transactional outbox and idempotent consumers, Redis only as cache/counters. MongoDB is removed.

### Shared Python conventions (reference implementation: `services/quote-service`)
- FastAPI app factory `app/main.py:create_app(settings, deps)` + `app_from_env` for uvicorn `--factory`.
- `app/core/`: pydantic-settings config, `AppError` + handlers → `{code, message, details?, correlationId}`, structlog JSON + pure-ASGI correlation-id middleware, PyJWT RS256 verification via JWKS behind a `KeyResolver`.
- SQLAlchemy 2 async + asyncpg; Alembic migrations run at container start.
- Events: aio-pika; outbox table + relay task; `processed_event` table for consumer dedupe.
- Tests: pytest + pytest-asyncio on **real PostgreSQL** (throwaway `initdb`/`pg_ctl` cluster or `TEST_DATABASE_URL`), fakeredis, `httpx.MockTransport` for other services, openapi-core response validation against the contract. Coverage ≥ 70%. ruff + mypy clean, pip-audit clean.
- Dummy data: every service ships an idempotent seed (`python -m app.seed`) so the platform is usable without real data.

## Consequences
- ➕ One toolchain (pip/pytest/ruff/mypy), one Dockerfile pattern, one test harness; contributors only need Python + Node (for React).
- ➕ PostgreSQL only: one database engine to operate, back up and inspect (Postgres MCP covers everything).
- ➖ auth, gateway and catalog are rewritten from Node.js; their specs, contracts and tests are the acceptance bar, so behaviour must stay identical.
- ➖ A Python gateway is slower than a Node/Envoy proxy; acceptable for this workload (NFR-1).
