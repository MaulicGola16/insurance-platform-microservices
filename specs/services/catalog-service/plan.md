# catalog-service — Plan

Rewritten from Express + MongoDB to **Python + FastAPI + PostgreSQL** per ADR-0004. External behaviour (contract, BR-1..BR-13, error codes, AC 1–8) is unchanged.

## Stack & libraries
| Concern | Choice |
|---|---|
| Runtime | Python 3.14 (local + `python:3.14.7-slim` image); deps pinned, resolved with `pip --uploaded-prior-to` |
| Web | FastAPI 0.163, Starlette 1.10, Uvicorn 0.54 (`uvicorn app.main:app_from_env --factory`) |
| Validation | Pydantic 2.14 request models with `extra="forbid"` + `strict=True` (no type coercion; unknown fields → 400) |
| Persistence | SQLAlchemy 2.1 async (`[asyncio]` extra → greenlet) + asyncpg 0.32; Alembic 1.20 |
| JWT | PyJWT 2.15 `PyJWKClient` (caches keys; cached keys keep working during a JWKS outage) |
| Logging | structlog JSON + pure-ASGI correlation-id/access-log middleware |
| Tests | pytest 9 + pytest-asyncio on **real PostgreSQL** (throwaway `initdb` cluster or `TEST_DATABASE_URL`), real `PyJWKClient` against a local JWKS stub, openapi-core contract checks |
| Lint | ruff (incl. bandit `S`), ruff format, mypy, pip-audit |

## Folder layout
```
services/catalog-service/
├── app/
│   ├── main.py            # app factory, body-limit + correlation middleware, /health, lifespan seed
│   ├── seed.py            # `python -m app.seed`
│   ├── seed_data.py       # 3 products × 2 plans, fixed UUIDs (SEED_IDS)
│   ├── api/catalog.py     # routes per catalog.yaml (thin)
│   ├── core/              # config, errors (+handlers), logging, security (JWT/JWKS)
│   ├── models/catalog.py  # ProductRow (version_id_col), PlanRow (JSONB fields)
│   ├── schemas/catalog.py # Pydantic request models + ListQuery
│   └── services/          # catalog_service.py, rules.py (BR-4..9), pricing.py (BR-11), views.py, seeding.py
├── alembic/ + alembic.ini
├── tests/{unit,integration}/ + fixtures/plan-detail.health-silver.json (shared with quote-service)
├── Dockerfile, requirements.txt, requirements-dev.txt, pyproject.toml
```

## Data design (PostgreSQL `catalog_db`, Alembic `0001`)
**products** — `id uuid PK`, `code text UNIQUE`, `type text CHECK (HEALTH|MOTOR|LIFE)`, `name`, `description`, `active bool`, `version int` (SQLAlchemy `version_id_col` → optimistic concurrency, BR-13), `created_at`, `updated_at`. Index `(type, active)`.
**plans** — `plan_id uuid PK`, `product_id FK`, `position int` (display order), `name`, `description`, `active`, JSONB `coverage`, `exclusions`, `sum_insured_options`, `term_options_months`, `add_ons`, `premium_rule` (incl. `version`, `effectiveFrom`). Index `product_id`.
Every plan write also touches the parent product, so concurrent edits of one product conflict (StaleDataError → 409 `CONCURRENT_MODIFICATION`). Money is integer paise (JSON ints / bigint-safe).

## Key flows
- **List (public)**: optional auth → filter `active=true` unless ADMIN + `includeInactive=true` → page ordered by `name, id` → summary with `startingPremium` from visible plans (BR-11).
- **Get plan (quote-service)**: 404 unless ADMIN or (product active AND plan active); `Cache-Control: public, max-age=30` (ADMIN: `no-store`).
- **Add/update plan**: Pydantic shape → `validate_plan` (400: terms, add-on codes, coverage ≤ max SI; basis mismatch) → band checks (422 `INVALID_BANDS`) → rule version bumps only if `rule_changed` (explicit fields) → commit.
- **Replace rule**: validated against the plan's options; always `version + 1`, `effectiveFrom = now`.
- **Seed**: idempotent insert-if-code-absent; seeded plans pass the same validation.

## Security
JWT RS256 via JWKS with `iss`/`aud`/`exp`; GET routes accept anonymous callers but reject invalid tokens (401); writes require `role=ADMIN` (401/403). JWKS unreachable with no cached key → 503 `SERVICE_UNAVAILABLE`. Body limit 256 kB → 413. Malformed ids → 404. No raw SQL built from input (SQLAlchemy expressions only).

## Configuration
| Variable | Example (dummy) | Purpose |
|---|---|---|
| PORT | 3002 | HTTP port |
| DATABASE_URL | postgresql+asyncpg://catalog_svc:changeme-catalog@localhost:5432/catalog_db | PostgreSQL |
| AUTH_JWKS_URL | http://auth-service:3001/.well-known/jwks.json | JWT keys |
| JWT_ISSUER / JWT_AUDIENCE | insurance-auth / insurance-platform | token checks |
| DEFAULT_TAX_RATE | 0.18 | BR-9 default |
| SEED_ON_START | true (local) | insert dummy catalog on start |
| LOG_LEVEL | INFO | |

## Testing strategy
Unit: band validation table, 400 vs 422 split, `rule_changed`, Decimal half-up, starting premium, timestamp format. Integration (real Postgres): every endpoint + error row, AC 1–8, shared PlanDetail fixture equality (values and key order), optimistic concurrency, JWKS outage with/without cached keys, idempotent seed. Gate: coverage ≥ 70% (`pyproject.toml`).

## Observability
structlog JSON with `correlationId`; `catalog.product_created`, `catalog.plan_created`, `catalog.rule_updated`, `catalog.product_status`. `GET /health` → `{status, checks: {postgres}}`.
