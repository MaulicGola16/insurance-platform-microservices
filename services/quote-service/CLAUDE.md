# quote-service

Prices plans from catalog premium rules + risk inputs, compares and saves quotes, and hands policy-service a locked, single-use quote at purchase.

- **Port:** 8001 · **Stores:** Redis (active quotes, TTL 30 min; plan cache 60 s) + PostgreSQL `quote_db` (saved quotes, 30 days, Alembic) · **Stack:** Python 3.14, FastAPI 0.163, SQLAlchemy 2.1 async, Pydantic 2
- **Skill:** `.claude/skills/quote-service/SKILL.md` · Conventions: root `CLAUDE.md`

## Commands
```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # (bin/ on Linux)
alembic upgrade head                                   # needs DATABASE_URL
uvicorn app.main:app_from_env --factory --reload --port 8001
pytest --cov=app        # unit + integration on REAL Postgres (auto initdb cluster, or TEST_DATABASE_URL); gate 70% in pyproject
ruff check . && ruff format --check . && mypy app
pip-audit -r requirements.txt
```

## Endpoints — contract: `specs/contracts/openapi/quote.yaml`
| Method | Path | Roles |
|---|---|---|
| POST | `/quotes` | public (optional JWT); `customerId` field AGENT only |
| GET | `/quotes` | CUSTOMER, AGENT, ADMIN (saved quotes) |
| GET | `/quotes/{quoteId}` | public for anonymous quotes; owner, assigned AGENT, ADMIN |
| DELETE | `/quotes/{quoteId}` | owner (SAVED only) |
| POST | `/quotes/{quoteId}/save` | CUSTOMER, AGENT (assigned) |
| POST | `/quotes/compare` | public, any role (2–3 ids) |
| POST | `/internal/quotes/{quoteId}/consume` | SERVICE token from policy-service only |
| GET | `/health` | public |

## Events & dependencies
- Events: none in v1.
- Sync: catalog-service `GET /catalog/plans/{planId}`; auth-service `GET /auth/users/{customerId}` with the caller's AGENT token (assignment check); JWKS. 2 s timeout, 2 retries (GET), breaker 5 failures/30 s → 503 `DEPENDENCY_UNAVAILABLE`.

## Rules most likely to be gotten wrong
- **BR-2** Use `Decimal` + `ROUND_HALF_UP`, never floats. `basePremium = round(baseRatePerLakh × sumInsured / 10,000,000)`; term multiplier applied before rounding subtotal; tax rounded separately. Worked example must give total **1,076,569** paise (12 m) / **2,153,139** (24 m).
- **BR-3** `age` for AGE basis, `vehicleAgeYears` for VEHICLE_AGE; no band → 422 `NOT_INSURABLE`.
- **BR-4** SI ∈ `sumInsuredOptions`, term ∈ `termOptionsMonths`, add-ons exist → else `INVALID_SUM_INSURED` / `INVALID_TERM` / `UNKNOWN_ADDON`.
- **BR-7** Save moves Redis → PG (`SAVED`, +30 days), binds anonymous quote to caller, deletes the Redis key.
- **BR-8** Anonymous quotes readable by anyone with the id; owned quotes: owner, their AGENT, ADMIN.
- **BR-10** Consume is **atomic and single-use** (Redis Lua script / conditional `UPDATE … RETURNING`); second consume → 409 `QUOTE_USED`; expired → 404 `QUOTE_EXPIRED`; other owner → 403.
- **BR-11** Compare: `cheapestQuoteId` (tie → earliest `createdAt`) and `highestSumInsuredQuoteId`.

## Gotchas
- Redis logical DB: quote uses **DB 0**; gateway owns DB 1 (ADR-0002).
- Ownership checks belong in `quote_service.py`, not routers.
- Forward the caller's `Authorization` only to auth-service; never log tokens or DOB-bearing inputs.
- Pydantic request models use `extra="forbid"`.
- `pricing.py` is a pure function — keep I/O out of it; target 100% coverage.

**Before coding:** read `specs/services/quote-service/{spec,plan,tasks}.md`.

## Implementation notes
- Active quotes are a Redis **hash** `quote:{id}` {data, status, customerId}; the consume Lua script edits fields only (no cjson — it turns `[]` into `{}`).
- Tests start a throwaway Postgres with `initdb`/`pg_ctl` (binaries must be on PATH) — **never pipe pg_ctl's stdout** on Windows: the server inherits the handle and `subprocess.run` hangs.
- Catalog/auth are stubbed with `httpx.MockTransport` (inject via `Deps(http=...)`); JWTs use a static `KeyResolver`.
- `tests/conftest.py` reads catalog-service's `tests/fixtures/plan-detail.health-silver.json` — if catalog changes the PlanDetail shape, these tests fail on purpose.
- Constitution rule 6: another customer's quote by id → 404 `QUOTE_NOT_FOUND` (not 403); staff (AGENT) outside assignment → 403.
- Windows tip: `kill $!` from Git Bash does not stop native processes — stop local servers with `taskkill /T`.
