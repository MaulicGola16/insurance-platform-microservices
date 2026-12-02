---
name: api-gateway
description: Extend and test the api-gateway (Python 3.14 / Starlette + uvicorn / httpx streaming reverse proxy / PyJWT JWKS / Redis fixed-window rate limits) — route table, public-route allowlist, JWT verification, identity headers, path guard for /internal, CORS, correlation ids. Use when creating, modifying or testing code under services/api-gateway/, or when adding a new public route or upstream service.
---

# api-gateway skill

Reference: `services/api-gateway/CLAUDE.md`, `specs/services/api-gateway/{spec,plan,tasks}.md`, ADR-0004.

## Layout
```
app/main.py            create_app(settings, Deps) — routes: /health, /api, /api/{rest:path}, catch-all 404
app/proxy.py           Gateway._handle: the request pipeline + streaming forward
app/core/routes.py     ROUTES (data), find_route, is_public, check_path (raw-path guard)
app/core/config.py     Settings (pydantic-settings; env names = AUTH_URL, RATE_LIMIT_*, …)
app/core/logging.py    EdgeMiddleware: correlation id, security headers, access log
app/core/cors.py       CorsMiddleware (403 for foreign preflights)
app/services/jwks.py   JwksVerifier (cache, refetch-on-unknown-kid, cooldown)
app/services/ratelimit.py  RateLimiter (Redis or memory) + draft-7 headers
tests/conftest.py      stub upstream/JWKS servers, `gateway(**env)` factory, Harness.token/bearer/raw
```

## Recipe: add an upstream service
1. Change `specs/02-architecture.md` §3 first.
2. Add a `*_url` field to `Settings` and the `upstreams` property; add the env var to `.env.example`.
3. Add a `Route(prefix, upstream, public=…, public_methods=…, write_role=…)` to `ROUTES`.
4. Update `tests/test_units.py::test_route_table_matches_architecture` and add the name to `UPSTREAMS` in `tests/conftest.py`.
5. Add an integration test: anonymous → 401 (or 200 if public), token → forwarded with `x-user-*`.

## Recipe: add a public route
```python
Route("/api/quotes", "quote", public=(("POST", "/api/quotes"), ("GET", "/api/quotes/:id")))
```
`:id` matches exactly one non-empty segment. A token, if sent, is still verified (BR-4).

## Recipe: add a rate limit
In `Gateway._handle`, after `_authenticate` if it is per user:
```python
if method == "POST" and path == "/api/claims" and user is not None:
    await self._limit("claims", f"user:{user['sub']}", s.rate_limit_claims_per_min, seen)
```
Add the setting + env var; test with `await gateway(rate_limit_claims_per_min=2)`.

## Recipe: add a test
```python
async def test_new_route_requires_token(gateway):
    h = await gateway()
    async with httpx.AsyncClient(base_url=h.url) as c:
        res = await c.get("/api/claims")
    assert (res.status_code, res.json()["code"]) == (401, "UNAUTHENTICATED")
    assert h.state.calls.get("claims", []) == []
```
Use `await h.raw("GET", "/api/x/../internal")` for paths httpx would normalise.

## Checklist before finishing
- `pytest --cov=app` green (≥ 70%), `ruff check .`, `ruff format --check .`, `mypy app`, `pip-audit -r requirements.txt`.
- No body/query/Authorization in logs; new paths pass `check_path`; `/internal` stays unreachable.
- Stop any local uvicorn you started (`taskkill /T` on Windows).
