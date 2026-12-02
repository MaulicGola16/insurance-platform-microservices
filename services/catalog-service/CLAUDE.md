# catalog-service

Owns insurance products (HEALTH, MOTOR, LIFE), plans, coverage, add-ons and versioned premium rules. Public browse + ADMIN management; source of pricing rules for quote-service.

- **Port:** 3002 · **DB:** PostgreSQL `catalog_db` (tables `products`, `plans`; Alembic) · **Stack:** Python 3.14, FastAPI, SQLAlchemy 2 async, Pydantic 2 (ADR-0004)
- **Skill:** `.claude/skills/catalog-service/SKILL.md` · Conventions: root `CLAUDE.md` · Reference Python service: `services/quote-service`

## Commands
```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # bin/ on Linux
alembic upgrade head                       # needs DATABASE_URL
python -m app.seed                         # dummy catalog (idempotent)
uvicorn app.main:app_from_env --factory --reload --port 3002
pytest --cov=app                           # real Postgres (auto initdb cluster or TEST_DATABASE_URL); gate 70%
ruff check . && ruff format --check . && mypy app && pip-audit -r requirements.txt
```

## Endpoints — contract: `specs/contracts/openapi/catalog.yaml`
| Method | Path | Roles |
|---|---|---|
| GET | `/catalog/products` | public (ADMIN may use `includeInactive=true`) |
| POST | `/catalog/products` | ADMIN |
| GET | `/catalog/products/{productId}` | public |
| PUT | `/catalog/products/{productId}` | ADMIN |
| PATCH | `/catalog/products/{productId}/status` | ADMIN |
| POST | `/catalog/products/{productId}/plans` | ADMIN |
| GET | `/catalog/plans/{planId}` | public — PlanDetail incl. premiumRule (quote-service) |
| PUT | `/catalog/plans/{planId}` | ADMIN |
| PUT | `/catalog/plans/{planId}/premium-rule` | ADMIN |
| GET | `/health` | public |

## Events & dependencies
Events: none. Outbound: auth-service JWKS only. Inbound: gateway; quote-service `GET /catalog/plans/{planId}` without a token.

## Rules most likely to be gotten wrong
- **BR-2** Plan visible only if plan **and** product are active; otherwise 404 for non-ADMIN.
- **BR-3** `includeInactive` ignored for non-ADMIN.
- **BR-4** HEALTH/LIFE → `AGE`, MOTOR → `VEHICLE_AGE` (mismatch → **400**); band problems → **422** `INVALID_BANDS`.
- **BR-9** Rule version bumps only when pricing fields change (`rule_changed` compares explicit fields); replace-rule always bumps.
- **BR-11** `startingPremium`: Decimal half-up, round(base) → round(subtotal) → round(tax) — same steps as quote-service.
- **BR-13** `ProductRow.version` is a SQLAlchemy `version_id_col`; plan writes also touch the product → 409 `CONCURRENT_MODIFICATION`.

## Gotchas
- `tests/fixtures/plan-detail.health-silver.json` is read by quote-service tests; the API output must equal it (values **and** key order, timestamps `YYYY-MM-DDTHH:MM:SS.mmmZ` via `views.iso`).
- Seed UUIDs are fixed (`app/seed_data.py` → `SEED_IDS`); Health Secure / Silver carries the quote worked-example rule.
- Request models are `strict` — `"123"` is not a number and `1.5` is not paise.
- Malformed path ids return 404, not 400.
- Tests start a throwaway Postgres (`initdb`/`pg_ctl` on PATH); never pipe pg_ctl's stdout on Windows.
- `SQLAlchemy[asyncio]` (greenlet) is required — keep the extra in `requirements.txt`.

**Before coding:** read `specs/services/catalog-service/{spec,plan,tasks}.md`.
