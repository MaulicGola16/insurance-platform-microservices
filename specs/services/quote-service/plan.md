# quote-service — Plan

## Stack & libraries
| Concern | Choice |
|---|---|
| Runtime | Python 3.14 (local + Docker image; libraries resolved with `pip --uploaded-prior-to`) |
| Web | FastAPI 0.163, Starlette 1.10, Uvicorn 0.54 (`uvicorn app.main:app_from_env --factory`) |
| Validation | Pydantic 2.14, pydantic-settings 2.16 |
| PostgreSQL | SQLAlchemy 2.1 (async) + asyncpg 0.32; Alembic 1.20 migrations |
| Redis | redis-py 8.1 (`redis.asyncio`). Active quote = hash `quote:{id}` {data, status, customerId} so the consume Lua script edits fields without JSON (cjson would turn `[]` into `{}`) |
| HTTP client | httpx 0.28 + tenacity 9.2 (retries) + small in-house `CircuitBreaker` (`app/services/clients.py`) — no pybreaker dependency |
| JWT | PyJWT 2.15 + cryptography (`PyJWKClient` behind a `KeyResolver` protocol; tests inject a static key) |
| Logging | structlog 26 (JSON) + pure-ASGI correlation-id/access-log middleware |
| Tests | pytest 9, pytest-asyncio 1.5, pytest-cov; **real PostgreSQL** (throwaway `initdb`/`pg_ctl` cluster, or `TEST_DATABASE_URL` in CI) migrated with Alembic; fakeredis[lua] (runs the consume script); `httpx.MockTransport` for catalog/auth; openapi-core validates responses against `quote.yaml` (replaces schemathesis) |
| Lint | ruff (incl. bandit `S` rules), mypy (`disallow_untyped_defs`) on `app/` |

## Folder layout
```
services/quote-service/
├── CLAUDE.md
├── app/
│   ├── main.py                 # app factory, routers, middleware, lifespan (DB/Redis pools)
│   ├── api/                    # quotes.py, internal.py, health.py — thin routers
│   ├── core/                   # config.py, security.py (JWT/JWKS, role deps), errors.py, logging.py, correlation.py
│   ├── models/                 # SQLAlchemy ORM: quote.py
│   ├── schemas/                # Pydantic: QuoteRequest, Quote, PremiumBreakdown, CompareRequest/Response, Error
│   ├── services/               # pricing.py (pure), quote_service.py, quote_store.py (Redis+PG), catalog_client.py, auth_client.py
│   └── events/                 # empty in v1 (no events)
├── alembic/ + alembic.ini
├── tests/{unit,integration,contract}/
├── Dockerfile
└── requirements.txt
```

## Data design
**Redis** — key `quote:{id}` → JSON of the full `Quote`, `EX 1800`. Plan cache `plan:{planId}` → catalog `PlanDetail` JSON, `EX 60`.

**PostgreSQL `quote_db`** — table `quotes` (saved and used-from-saved quotes):
| Column | Type | Constraint |
|---|---|---|
| id | uuid | PK |
| customer_id | uuid | NOT NULL |
| created_by_agent_id | uuid | NULL |
| product_id | text | NOT NULL |
| product_type | text | CHECK in (HEALTH, MOTOR, LIFE) |
| plan_id | uuid | NOT NULL |
| plan_name | text | NOT NULL |
| premium_rule_version | int | NOT NULL |
| inputs | jsonb | NOT NULL |
| breakdown | jsonb | NOT NULL |
| total_premium | bigint | NOT NULL, > 0 |
| currency | char(3) | DEFAULT 'INR' |
| status | text | CHECK in (SAVED, USED, EXPIRED) |
| expires_at | timestamptz | NOT NULL |
| created_at, updated_at | timestamptz | NOT NULL |

Indexes: `(customer_id, status)`, `(expires_at) WHERE status = 'SAVED'`.
Migrations: Alembic, `alembic upgrade head` at container start.

## Key flows
**Create quote (`POST /quotes`)**
1. Validate body (Pydantic). Resolve caller from optional JWT.
2. If `customerId` present: caller must be AGENT → `auth_client.get_user(customerId, caller_token)`; 403 from auth → 403.
3. `catalog_client.get_plan(planId)` (Redis cache → HTTP). 404 or `active=false` → `PLAN_NOT_AVAILABLE`.
4. `pricing.calculate(plan, inputs)` — pure function, `Decimal`, `ROUND_HALF_UP`; raises domain errors (BR-2..BR-4).
5. Build Quote (`ACTIVE`, `expiresAt = now+30m`, `customerId` = caller if CUSTOMER), `SET quote:{id} … EX 1800`, return 201.

**Save** — load from Redis (or PG if already SAVED) → authz (BR-8) → in a PG transaction INSERT status SAVED, `expires_at = now+30d` → `DEL quote:{id}` → return.

**Consume (atomic, BR-10)**
1. Require SERVICE token with `client_id = policy-service`.
2. **Redis path:** Lua script on hash `quote:{id}`: missing → `NOT_FOUND`; `status ≠ ACTIVE` → `USED`; `customerId` set and ≠ buyer → `FORBIDDEN`; else `HSET status USED customerId buyer` (TTL untouched). One script = atomic.
3. **PG path** (if not in Redis):
   `UPDATE quotes SET status='USED', updated_at=now() WHERE id=:id AND status='SAVED' AND expires_at>now() AND customer_id=:buyer RETURNING *`.
   0 rows → `SELECT` to classify: missing/expired → 404 `QUOTE_EXPIRED`, USED → 409, other owner → 403.
4. Return the Quote.

**Compare** — fetch each id (Redis → PG), apply BR-8, compute both ids, return.

**Expiry housekeeping** — on read, treat `SAVED` with `expires_at < now` as expired (404); a daily asyncio task sets them to `EXPIRED`.

## Security implementation
- `core/security.py`: `PyJWKClient(AUTH_JWKS_URL)` with caching; verify RS256, `iss`, `aud`, `exp`. Dependencies `optional_user`, `require_user`, `require_roles(...)`, `require_service("policy-service")`.
- Ownership checks in `quote_service`, never only in routers.
- Internal router mounted at `/internal`; gateway never routes it (and it rejects non-SERVICE tokens anyway).
- Pydantic `extra="forbid"` on request models; numeric bounds per contract.
- Forward the caller's `Authorization` header only to auth-service for assignment checks; never log it.

## Integrations
| Target | Call | Timeout | Retry | Breaker |
|---|---|---|---|---|
| catalog-service | `GET /catalog/plans/{planId}` | 2 s | 2 retries, exp. backoff 100→400 ms (GET only) | open after 5 failures / 30 s |
| auth-service | `GET /auth/users/{customerId}` with caller token | 2 s | 2 retries | open after 5 failures / 30 s |
| auth-service | JWKS fetch | 2 s | on cache miss | – |

Circuit open or exhausted retries → 503 `DEPENDENCY_UNAVAILABLE`. `X-Correlation-Id` propagated on every call. No messaging in v1.

## Configuration
| Variable | Example (dummy) | Purpose |
|---|---|---|
| PORT | 8001 | HTTP port |
| DATABASE_URL | postgresql+asyncpg://quote_svc:changeme-quote@localhost:5432/quote_db | PG |
| REDIS_URL | redis://localhost:6379/0 | Quotes + plan cache (DB 0; gateway uses DB 1 — ADR-0002) |
| CATALOG_SERVICE_URL | http://localhost:3002 | Plan lookup |
| AUTH_SERVICE_URL | http://localhost:3001 | Assignment checks |
| AUTH_JWKS_URL | http://localhost:3001/.well-known/jwks.json | JWT verification |
| JWT_ISSUER | insurance-auth | |
| JWT_AUDIENCE | insurance-platform | |
| QUOTE_TTL_SECONDS | 1800 | Unsaved quote TTL |
| SAVED_QUOTE_TTL_DAYS | 30 | Saved quote validity |
| PLAN_CACHE_TTL_SECONDS | 60 | Catalog cache |
| LOG_LEVEL | INFO | |

## Testing strategy
- **Unit** (`tests/unit`): `pricing.calculate` — worked example (12 and 24 months), rounding edge `.5`, band boundaries (min/max inclusive), no-band → NOT_INSURABLE, invalid SI/term/add-on; authz rules (BR-8, BR-9) with fake stores.
- **Integration** (`tests/integration`, testcontainers Postgres + Redis, respx for catalog/auth): create → get → save → consume; TTL expiry (short TTL via config); **concurrent consume** with `asyncio.gather` → exactly one success; PG consume ownership.
- **Contract**: schemathesis against `specs/contracts/openapi/quote.yaml` (response schemas & status codes); a respx fixture validated against `catalog.yaml` `PlanDetail`.
- **Gate**: `pytest --cov=app --cov-fail-under=70`; `pricing.py` aims for 100%.

## Observability
- structlog JSON: `timestamp, level, service=quote-service, correlationId, userId, route, status, durationMs`. Never log tokens or full inputs with DOB.
- Correlation middleware: read or generate `X-Correlation-Id`, echo in response.
- `GET /health` → `{status, checks: {postgres, redis, catalog}}` (catalog check non-fatal: `DEGRADED` noted in checks, status stays UP).
- Counters in logs: `quotes_created`, `quotes_saved`, `quotes_consumed`, `quote_not_insurable`.
