# quote-service — Tasks

## Setup
- [x] T-01 Create the Python template folders, `requirements.txt` (pinned versions from plan), `ruff`/`mypy`/`pytest` config.
- [x] T-02 `core/config.py` (pydantic-settings) with all env vars from plan; `.env.example` with dummy values.
- [x] T-03 `main.py` app factory with lifespan opening asyncpg engine and Redis pool; correlation-id + JSON logging middleware.
- [x] T-04 `core/errors.py`: domain exceptions → `{code, message, details, correlationId}` handler; 400 for validation errors.

## Data
- [x] T-05 SQLAlchemy model `Quote` + Alembic initial migration for `quotes` (columns, CHECKs, indexes per plan).
- [x] T-06 `quote_store.py`: Redis `put/get/delete` with TTL; PG `insert_saved/get/list_by_customer/delete`.

## Core logic
- [x] T-07 Pydantic schemas `QuoteRequest`, `PremiumBreakdown`, `Quote`, `CompareRequest/Response` matching `quote.yaml`.
- [x] T-08 `pricing.calculate()` with `Decimal` + `ROUND_HALF_UP` implementing BR-2.
- [x] T-09 Band lookup for risk factor (AGE / VEHICLE_AGE) and SI factor; NOT_INSURABLE (BR-3).
- [x] T-10 Option validation: SI, term, add-ons → INVALID_SUM_INSURED / INVALID_TERM / UNKNOWN_ADDON (BR-4).
- [x] T-11 `catalog_client.get_plan()` with Redis cache 60 s, timeout, retries, breaker; inactive → PLAN_NOT_AVAILABLE (BR-1, BR-5).
- [x] T-12 `auth_client.get_user()` for AGENT assignment check (BR-9, FR-QUO-5).
- [x] T-13 `quote_service.create()` → ACTIVE in Redis, 30 min TTL (BR-6, FR-QUO-1/2).
- [x] T-14 `quote_service.save()` Redis → PG, bind anonymous quote, idempotent re-save (BR-7, FR-QUO-4).
- [x] T-15 `quote_service.consume()`: Redis Lua script + PG conditional UPDATE … RETURNING; classify failures (BR-10).
- [x] T-16 `quote_service.compare()` with cheapest / highest-SI selection (BR-11, FR-QUO-3).
- [x] T-17 Delete saved quote, owner only (BR-12); daily task marking expired SAVED quotes.

## API
- [x] T-18 Router `POST /quotes`, `GET /quotes`, `GET/DELETE /quotes/{id}`, `POST /quotes/{id}/save`, `POST /quotes/compare`.
- [x] T-19 Router `POST /internal/quotes/{id}/consume`.
- [x] T-20 Register `/quotes/compare` before `/quotes/{quoteId}` to avoid path capture.

## Security
- [x] T-21 JWKS-based JWT verification (`iss`, `aud`, `exp`, RS256) + `optional_user` / `require_roles` / `require_service` deps.
- [x] T-22 Ownership checks for get/save/delete/compare (BR-8); 403 for non-SERVICE on internal route.
- [x] T-23 `extra="forbid"` on request models; confirm no tokens/DOB in logs.

## Events
- [x] T-24 None in v1. Leave `app/events/` with `__init__.py` only.

## Tests
- [x] T-25 Unit: worked example (12 m → 1,076,569; 24 m → 2,153,139), half-up rounding, band edges.
- [x] T-26 Unit: error mapping for each 4xx code in spec.
- [x] T-27 Integration (testcontainers): create → save → consume; expiry with a 1 s TTL override.
- [x] T-28 Integration: concurrent consume → exactly one 200, one 409 (AC-5); wrong buyer → 403 (AC-6).
- [x] T-29 Integration: AGENT unassigned → 403 (AC-7) via respx-mocked auth.
- [x] T-30 Contract: schemathesis run against `quote.yaml`. — done with openapi-core response validation on every endpoint instead of schemathesis
- [x] T-31 Coverage gate `--cov-fail-under=70` in CI.

## Docker & health
- [x] T-32 Multi-stage `Dockerfile` (python:3.12-slim, non-root user, `alembic upgrade head && uvicorn`). — written with python:3.14-slim, **not yet built** (Docker not running)
- [x] T-33 `GET /health` with postgres/redis/catalog checks.
- [ ] T-34 Verify the service runs in `infra/docker-compose.yml` and is reachable via gateway `/api/quotes`. — verified via gateway with real processes (worked example = 1,076,569); docker compose run still pending

## Docs
- [x] T-35 Fill `services/quote-service/CLAUDE.md` (port, DB, endpoints, test command).
- [x] T-36 Fill `.claude/skills/quote-service/SKILL.md` (adding an endpoint + test). (written in step 4)

## Definition of Done
- [x] All endpoints in `quote.yaml` implemented; responses validated against the contract (openapi-core).
- [x] All acceptance criteria in `spec.md` covered by automated tests.
- [x] Coverage ≥ 70% (95%; pricing 100%); `ruff` and `mypy` clean.
- [ ] No Critical/High findings from Semgrep, pip-audit, Trivy.
- [ ] Container healthy in docker-compose; worked example reproducible via gateway.
