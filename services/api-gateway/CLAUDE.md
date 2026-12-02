# api-gateway

Single public entry: routes `/api/**` to services, validates JWTs, rate-limits, CORS, correlation ids, blocks `/internal/**`. No business logic, no business data.

- **Port:** 8080 · **Store:** Redis logical DB 1, key prefix `gw:rl:` (rate-limit counters only) · **Stack:** Python 3.14, Starlette + uvicorn, httpx streaming proxy, PyJWT (ADR-0004)
- **Skill:** `.claude/skills/api-gateway/SKILL.md` · Conventions: root `CLAUDE.md`

## Commands
```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt     # bin/ on Linux
uvicorn app.main:app_from_env --factory --reload --port 8080 --no-proxy-headers  # empty REDIS_URL → in-memory limits
pytest --cov=app                    # real HTTP: stub upstreams + stub JWKS + gateway under uvicorn; gate 70%
ruff check . && ruff format --check . && mypy app && pip-audit -r requirements.txt
```

## Routing (BR-1) — strip `/api`, forward the rest (raw path + query, streamed)
| Prefix | Upstream | Public (no token) |
|---|---|---|
| `/api/auth` | auth-service:3001 | POST signup, login, refresh |
| `/api/catalog` | catalog-service:3002 | all GET/HEAD; writes need ADMIN (BR-6) |
| `/api/quotes` | quote-service:8001 | POST `/api/quotes`, GET `/api/quotes/{id}`, POST `/api/quotes/compare` |
| `/api/policies` | policy-service:8081 | – |
| `/api/payments` | payment-service:8082 | – |
| `/api/claims` | claims-service:8003 | – |
| `/api/notifications` | notification-service:8002 | – |
| `/api/knowledge` | rag-service:8004 | – (document writes ADMIN-only, enforced in rag-service) |
| `/api/assistant` | agent-service:8005 | – |
Route table lives in `app/core/routes.py` (`ROUTES`). `GET /health` is the gateway's own. No contract of its own — it exposes the union of `specs/contracts/openapi/*.yaml`.

## Rules most likely to be gotten wrong
- **BR-4** Token on a public route is still verified; invalid → 401 (never silently anonymous).
- **BR-3** RS256 only, `iss=insurance-auth`, `aud=insurance-platform`, 30 s skew; `role=SERVICE` → 401.
- **BR-5** Strip client `X-User-Id`/`X-User-Role`, set them from the verified token; forward `Authorization` unchanged.
- **BR-7** `check_path` on the **raw** path: `..`, `.`, `%2F`, `%5C`, `//`, `\`, bad/double encoding, any `internal` segment, unknown prefix → 404.
- **BR-8** 100/min/IP global; 10/min/IP login+signup; 30/min/IP anonymous `POST /api/quotes`; 10/min/user `POST /api/payments`; 20/min/user `POST /api/assistant/chat` + `POST /api/knowledge/ask` (ADR-0005); 429 `RATE_LIMITED` + `Retry-After` + `RateLimit` headers; `/health` exempt; Redis down → `RATE_LIMIT_FAIL_OPEN`.
- **BR-9** `X-Correlation-Id` kept only if `^[A-Za-z0-9-]{8,64}$`, else uuid4; echoed on every response, forwarded upstream.
- **BR-11** Can't connect (refused/DNS/connect timeout) → 503 `SERVICE_UNAVAILABLE`; no response in `UPSTREAM_TIMEOUT_MS` (`AI_UPSTREAM_TIMEOUT_MS` = 90 s for `/api/knowledge`, `/api/assistant`) → 504 `GATEWAY_TIMEOUT`; upstream error bodies pass through.
- **BR-12** Body ≤ 1 MB; `POST /api/claims/{id}/documents` and `POST /api/knowledge/documents` ≤ 11 MB → 413 (Content-Length checked up front, streamed bytes counted).
- **BR-13** JWKS cached `JWKS_CACHE_MS`; unknown `kid` → one refetch per `JWKS_COOLDOWN_MS`; stale keys used if refetch fails; no key at all → 503.

## Gotchas
- Pipeline order is in `app/proxy.py::Gateway._handle` — path guard → IP limits → authenticate → user/anon limits → RBAC → body limit → proxy. Keep it.
- Never parse bodies; never log bodies, query strings or `Authorization`.
- Run uvicorn with `--no-proxy-headers` so only `TRUST_PROXY` decides the client IP (else `X-Forwarded-For` spoofs rate limits).
- On Windows a closed port gives a *connect timeout*, not "refused" — that is why `ConnectTimeout` maps to 503.
- Tests: session-scoped event loop (pyproject); raw-path cases go through `Harness.raw()` because httpx normalises `..`.

**Before coding:** read `specs/services/api-gateway/{spec,plan,tasks}.md`.
