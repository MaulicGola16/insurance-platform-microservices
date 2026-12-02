# catalog-service — Tasks (Python + FastAPI + PostgreSQL rewrite, ADR-0004)

## Setup
- [x] T-01 Python layout per plan.md; `requirements.txt` / `requirements-dev.txt` pinned; ruff/mypy/pytest config in `pyproject.toml`.
- [x] T-02 `core/config.py` (pydantic-settings), `.env.example` with dummy values.
- [x] T-03 App factory, correlation-id + access-log middleware, body limit 256 kB.

## Data
- [x] T-04 SQLAlchemy models `ProductRow` (version_id_col) + `PlanRow` (JSONB); Alembic `0001` (unique code, type CHECK, indexes).
- [x] T-05 Indexes via Alembic (replaces migrate-mongo).
- [x] T-06 Idempotent dummy seed (3 products × 2 plans, fixed UUIDs) — `python -m app.seed` / `SEED_ON_START=true`.

## Core logic
- [x] T-07 `rules.py`: basis/type (BR-4), bands (BR-5), options vs bands (BR-6), terms/add-ons (BR-7), coverage (BR-8).
- [x] T-08 Rule versioning on create/update/replace (BR-9), `rule_changed` by explicit fields.
- [x] T-09 Visibility public vs ADMIN (BR-2, BR-3).
- [x] T-10 `startingPremium` with Decimal half-up, quote-service rounding steps (BR-11).
- [x] T-11 Product create / update (immutable code/type) / status (BR-1, BR-10).
- [x] T-12 Plan add / update / detail / replace rule.

## API
- [x] T-13 Pydantic request models (`extra="forbid"`, strict) mirroring `catalog.yaml`.
- [x] T-14 Public routes (FR-CAT-1, FR-CAT-4).
- [x] T-15 Admin routes (FR-CAT-2, FR-CAT-3).
- [x] T-16 Error mapping: `PRODUCT_CODE_TAKEN`, `CONCURRENT_MODIFICATION`, `INVALID_BANDS`, 404/413/503.

## Security
- [x] T-17 Optional auth on GETs (invalid token still 401), ADMIN on writes, JWKS outage → 503 only without cached key.
- [x] T-18 Body limit, strict validation, malformed ids → 404, page size ≤ 100.

## Tests
- [x] T-19 Unit tests for T-07..T-10.
- [x] T-20 Integration tests on real PostgreSQL for every endpoint and error row.
- [x] T-21 Acceptance criteria 1–8.
- [x] T-22 Contract checks (openapi-core) + shared `plan-detail.health-silver.json` fixture equality.
- [x] T-23 Coverage gate 70% (actual 97%).

## Docker & health
- [x] T-24 `GET /health` with Postgres ping.
- [ ] T-25 Dockerfile (python:3.14.7-slim, non-root, `alembic upgrade head` on start) — written, not yet built in compose.

## Docs
- [x] T-26 `services/catalog-service/CLAUDE.md` + `.claude/skills/catalog-service/SKILL.md` updated for Python.
- [x] T-27 Contract unchanged (behaviour identical to the Node version).

## Definition of Done
- [x] All endpoints in `catalog.yaml` implemented; contract checks pass
- [x] Acceptance criteria 1–8 pass
- [ ] Seeded catalog browsable through the gateway in docker compose
- [x] Coverage ≥ 70%, ruff/mypy clean, pip-audit clean (Semgrep pending)
- [x] No secrets committed; `.env.example` complete
- [ ] `/health` UP in docker compose
