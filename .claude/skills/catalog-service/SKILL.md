---
name: catalog-service
description: Scaffold and extend the catalog-service (Python 3.14 / FastAPI / SQLAlchemy 2 async / PostgreSQL / Pydantic 2) — products, plans, coverage, add-ons and versioned premium rules with band validation and the dummy-data seed. Use when creating, modifying or testing code under services/catalog-service/, or when changing the premium-rule structure that quote-service depends on.
---

# catalog-service skill

Python + FastAPI + PostgreSQL (ADR-0004). Same structure as `services/quote-service`.

## Layout — where things go
| Path | Put here |
|---|---|
| `app/api/catalog.py` | Thin routes: parse id (`parse_id` → 404 if malformed), call service, return dict |
| `app/schemas/catalog.py` | Pydantic request models — always `_Strict` (`extra="forbid"`, `strict=True`) |
| `app/services/catalog_service.py` | Use cases, visibility, versioning, commits (`_commit` maps StaleData/Integrity errors) |
| `app/services/rules.py` | Pure validation (400 vs 422 split) + `rule_changed` |
| `app/services/pricing.py` | Decimal half-up indicative premium |
| `app/services/views.py` | Response shapes (key order matters for the shared fixture) |
| `app/models/catalog.py` + `alembic/versions/` | Tables; every schema change = new Alembic revision |
| `app/seed_data.py` | Dummy catalog with fixed UUIDs |

## Patterns
**Admin route**
```python
@router.put("/plans/{planId}")
async def update_plan(planId: str, _admin: Admin, body: PlanInput, svc: Svc) -> dict[str, Any]:
    return await svc.update_plan(parse_id(planId, "Plan"), body)
```
Dependencies (`Admin`, `Optional`) run before body validation, so a CUSTOMER with a bad body gets 403, not 400.

**Write with optimistic concurrency**
```python
async with self.sessions() as s:
    plan = await self._load_plan(s, plan_id, True)
    plan.name = data["name"]
    plan.product.updated_at = self.clock()   # bump product version so concurrent edits conflict
    await self._commit(s)                    # StaleDataError → 409 CONCURRENT_MODIFICATION
```
Assign new JSONB values (don't mutate lists/dicts in place) so SQLAlchemy sees the change.

**Errors**: raise `errors.validation([...])`, `errors.not_found("Plan")`, `errors.invalid_bands([...])`, etc. — handlers render `{code, message, details?, correlationId}`.

## Recipe — add an endpoint
1. Add it to `specs/contracts/openapi/catalog.yaml` first.
2. Request model in `schemas/catalog.py` (`_Strict`).
3. Use case in `catalog_service.py`; response via `views.py`.
4. Route in `api/catalog.py` with `Admin` or `Optional`.
5. Test in `tests/integration/test_catalog_api.py` incl. `assert_contract(res)` and the 401/403/404 cases.
6. Tick `specs/services/catalog-service/tasks.md`.

## Recipe — add a test
```python
async def test_admin_can_rename_product(ctx):
    res = await ctx.client.put(f"/catalog/products/{SEED_IDS['healthProduct']}", headers=ctx.auth(),
                               json={"code": "HEALTH-SECURE", "type": "HEALTH", "name": "Renamed"})
    assert (res.status_code, res.json()["name"]) == (200, "Renamed")
    assert_contract(res)
```
`ctx` gives a seeded real-Postgres DB, `ctx.auth(role)` headers signed with the stub JWKS key, `ctx.clock.now` to fix time, `ctx.jwks.down = True` for outages.

## Checklist before finishing
- [ ] `pytest --cov=app` green, coverage ≥ 70%; shared fixture test still passes
- [ ] `ruff check .`, `ruff format --check .`, `mypy app`, `pip-audit -r requirements.txt` clean
- [ ] Contract updated first; money stays integer paise; no in-place JSONB mutation
- [ ] tasks.md ticked; CLAUDE.md updated if commands/rules changed
