---
name: auth-service
description: Extend and test the auth-service (Python 3.14 / FastAPI / SQLAlchemy 2 async / PostgreSQL / PyJWT RS256 / bcrypt) — signup, login, lockout, refresh-token rotation, JWKS, user and agent management, service tokens, demo seed users. Use when creating, modifying or testing code under services/auth-service/, or when changing how tokens are issued or verified.
---

# auth-service skill

## Layout
```
services/auth-service/
├── app/main.py              # create_app(settings, Deps) + app_from_env (uvicorn --factory)
├── app/core/                # config (pydantic-settings), errors (AppError → Error shape), logging, keys (KeyMaterial)
├── app/api/routes.py        # all routes; app/api/deps.py: principal / roles(...) dependencies
├── app/services/            # tokens.py (Passwords, Tokens), auth_service.py (use cases + visibility rules)
├── app/models/user.py       # User, RefreshToken (SQLAlchemy)
├── app/schemas/auth.py      # request/response models (extra="forbid")
├── app/seed.py, app/keys.py # demo users; RSA key generator
├── alembic/versions/        # migrations (enums + CHECK constraints)
└── tests/                   # conftest (real Postgres via initdb), unit/, integration/
```

## Patterns
```python
# role-guarded route (app/api/routes.py)
@router.get("/auth/users")
async def list_users(_: Admin, svc: Svc, page: Page = 0, size: Size = 20) -> dict[str, Any]:
    return await svc.list_users(None, page, size)

# domain error → {code, message, correlationId}
raise errors.forbidden("Customer is not assigned to this agent")

# use case = one transaction
async with self.sessions.begin() as s:
    user = await s.get(User, user_id)
```
- Ownership/visibility lives in `AuthService`, never in routes.
- Use `self.clock()` for time; tests drive `FakeClock`.

## Add an endpoint
1. Update `specs/contracts/openapi/auth.yaml` first.
2. Request/response model in `app/schemas/auth.py` (`extra="forbid"`).
3. Use case in `AuthService` (transaction + authorization).
4. Route in `app/api/routes.py` with the right dependency (`User`, `Admin`, `Agent`, `Staff`, `ServiceCaller`).
5. Integration test in `tests/integration/test_auth_api.py` incl. `assert_contract(res)` and the 401/403/404 cases.
6. Tick `specs/services/auth-service/tasks.md`.

## Add a test
```python
async def test_customer_cannot_list_users(ctx):
    t = (await signup(ctx)).json()
    res = await ctx.client.get("/auth/users", headers=bearer(t["accessToken"]))
    assert (res.status_code, res.json()["code"]) == (403, "FORBIDDEN")
```

## Before finishing
- `pytest --cov=app` (≥ 70%), `ruff check .`, `ruff format --check .`, `mypy app`, `pip-audit -r requirements.txt`.
- No secrets/keys committed; `.env.example` updated for new settings.
