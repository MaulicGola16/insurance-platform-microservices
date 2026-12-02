# api-gateway — Plan

## Stack & libraries
| Concern | Choice |
|---|---|
| Runtime | Python 3.14 (ADR-0004), Starlette 1.10 app served by uvicorn 0.54 (`--factory --no-proxy-headers --no-server-header`) |
| Proxy | httpx 0.28 `AsyncClient` — request **and** response bodies streamed (`content=` async generator, `aiter_raw()`); hop-by-hop headers dropped; upstream picked from the route table |
| JWT / JWKS | PyJWT 2.15 — own JWKS cache (`app/services/jwks.py`): TTL `JWKS_CACHE_MS`, one refetch per unknown `kid` per `JWKS_COOLDOWN_MS`, stale keys served if a refetch fails |
| Rate limiting | own fixed-window limiter (`app/services/ratelimit.py`): Redis 8 client (`INCR`+`EXPIRE` pipeline, DB 1, prefix `gw:rl:`) or in-memory when `REDIS_URL` is empty; draft-7 `RateLimit`/`RateLimit-Policy` headers |
| Security headers / CORS | pure-ASGI `EdgeMiddleware` (helmet-equivalent headers, correlation id, access log) + `CorsMiddleware` |
| Logging | structlog 26 JSON — method, path (no query), status, durationMs, correlationId, userId, upstream; never bodies or Authorization |
| Config | pydantic-settings 2.16 (same env var names as the former Node gateway) |
| Tests | pytest 9 + pytest-asyncio (session loop), real HTTP: uvicorn stub upstream + stub JWKS (key rotation/outage), gateway under uvicorn, raw-socket client for unnormalised paths, fakeredis |
| Lint | ruff (incl. bandit `S`), mypy, pip-audit |

No database (ADR-0002/0004): only Redis for rate-limit counters, logical DB 1 with key prefix `gw:rl:` so it never collides with quote-service data.

## Folder layout
Python template (ADR-0004):
```
services/api-gateway/
├── CLAUDE.md
├── app/
│   ├── main.py              # create_app(settings, deps) + app_from_env (uvicorn --factory); /health
│   ├── proxy.py             # Gateway pipeline: path guard → limits → auth → RBAC → body limit → stream proxy
│   ├── core/                # config.py, routes.py (route table + check_path), errors.py, logging.py (EdgeMiddleware), cors.py
│   └── services/            # jwks.py (verifier + cache), ratelimit.py
├── tests/                   # conftest.py (stub servers, harness), test_gateway.py, test_units.py
├── Dockerfile
├── pyproject.toml, requirements.txt, requirements-dev.txt
└── .env.example
```

## Data design
No persistent data. Redis keys `gw:rl:<limiter>:<ip:…|user:…>:<windowStart>` (limiters: global, auth, quote, payment), TTL 61 s.
Route table (`app/core/routes.py`, `ROUTES`) is data, not code (same entries as below):
```js
[{ prefix: '/api/auth', target: AUTH_URL, public: [['POST','/api/auth/signup'],['POST','/api/auth/login'],['POST','/api/auth/refresh']] },
 { prefix: '/api/catalog', target: CATALOG_URL, publicMethods: ['GET'], writeRole: 'ADMIN' },
 { prefix: '/api/quotes', target: QUOTE_URL, public: [['POST','/api/quotes'], ['GET','/api/quotes/:id'], ['POST','/api/quotes/compare']] },
 { prefix: '/api/policies', target: POLICY_URL }, ...]
```

## Key flows
Middleware order for every request:
1. `helmet`, `cors` (BR-10) — preflight answered here.
2. `correlationId` (BR-9) — set `req.correlationId`, response header.
3. `pino-http` logger with correlationId.
4. `pathGuard` (BR-7) — decode, normalise, reject traversal/internal/unknown prefix → 404.
5. `rateLimit` global (BR-8), then login-specific limiter on `POST /api/auth/login`.
6. `authenticate` (BR-2..BR-5): strip `X-User-*`; if route public and no token → continue anonymously; else verify → set headers or 401.
7. `requireRole` for catalog writes (BR-6).
8. Body-size check from `Content-Length` (BR-12); proxies stream, so also cap streamed bytes.
9. Proxy: strip `/api`, forward the **raw** path + query to the upstream base URL with httpx (streamed); `ConnectError`/`ConnectTimeout` (unreachable) → 503, read/write timeout after `UPSTREAM_TIMEOUT_MS` → 504 (BR-11).
10. `errorHandler` — uniform error body.

## Security implementation
- **JWT:** `jose.createRemoteJWKSet(new URL(AUTH_JWKS_URL), { cacheMaxAge: 600000, cooldownDuration: 30000 })`; `jwtVerify(token, jwks, { issuer, audience, algorithms: ['RS256'], clockTolerance: 30 })`. Reject `alg: none`/HS* implicitly via `algorithms`. Reject `role === 'SERVICE'`.
- **Header spoofing:** delete `x-user-id`, `x-user-role` from incoming headers before any routing decision.
- **Internal routes:** normalise with `path.posix.normalize(decodeURIComponent(url))` and compare to original; reject mismatch, `%2F`/`%5C`, and any upstream path starting with `/internal`.
- **Rate limits:** `app.set('trust proxy', TRUST_PROXY)` so `req.ip` is correct behind a load balancer; default `false` locally.
- **helmet** defaults; `x-powered-by` disabled; no request bodies or Authorization headers logged.

## Integrations
- **Sync:** HTTP proxy to the 7 upstreams (URLs from env), 10 s timeout, no retries (non-idempotent requests pass through; clients retry with `Idempotency-Key`).
- **JWKS:** `GET http://auth-service:3001/.well-known/jwks.json` (internal network).
- **Redis:** ioredis, `enableOfflineQueue: false`, connect timeout 2 s; failure mode per `RATE_LIMIT_FAIL_OPEN`.
- **Messaging:** none.

## Configuration
| Variable | Example (dummy) | Purpose |
|---|---|---|
| PORT | 8080 | HTTP port |
| AUTH_URL | http://auth-service:3001 | upstream |
| CATALOG_URL | http://catalog-service:3002 | upstream |
| QUOTE_URL | http://quote-service:8001 | upstream |
| POLICY_URL | http://policy-service:8081 | upstream |
| PAYMENT_URL | http://payment-service:8082 | upstream |
| CLAIMS_URL | http://claims-service:8003 | upstream |
| NOTIFICATION_URL | http://notification-service:8002 | upstream |
| AUTH_JWKS_URL | http://auth-service:3001/.well-known/jwks.json | JWKS source |
| JWT_ISSUER | insurance-auth | expected `iss` |
| JWT_AUDIENCE | insurance-platform | expected `aud` |
| REDIS_URL | redis://:changeme-local@localhost:6379/1 | rate-limit store (empty → in-memory) |
| RATE_LIMIT_AUTH_PER_MIN | 10 | login + signup |
| RATE_LIMIT_ANON_QUOTE_PER_MIN | 30 | anonymous POST /api/quotes |
| RATE_LIMIT_PAYMENT_PER_MIN | 10 | per user, POST /api/payments |
| JWKS_CACHE_MS / JWKS_COOLDOWN_MS | 600000 / 30000 | BR-13 |
| RATE_LIMIT_GLOBAL_PER_MIN | 100 | BR-8 |
| RATE_LIMIT_FAIL_OPEN | true | Redis-down behaviour |
| CORS_ORIGINS | http://localhost:5173,http://localhost:5174 | BR-10 |
| UPSTREAM_TIMEOUT_MS | 10000 | BR-11 |
| MAX_BODY_BYTES | 1048576 | BR-12 default |
| MAX_UPLOAD_BYTES | 11534336 | BR-12 claims documents |
| TRUST_PROXY | false | use X-Forwarded-For for client IP (rate limits) |
| LOG_LEVEL | info | pino level |

## Testing strategy
- **Unit** (`tests/test_units.py`): settings validation, route table vs 02-architecture §3, public allowlist, `check_path` table, correlation-id regex, limiter windows/headers/pruning, health payload.
- **Integration** (`tests/test_gateway.py`): real HTTP — one uvicorn stub serving every upstream under a base-path prefix (records calls; `/slow`, `/boom`), stub JWKS with rotation/outage, claims pointed at a closed port, gateway under uvicorn. Covers AC 1–8, every error-table row (401/403/404/413/429/503/504), CORS, body limits (Content-Length and chunked), Redis-shared limits (fakeredis), fail-open/closed, TRUST_PROXY.
- **Gate**: `pytest --cov=app` with `fail_under = 70` (currently 97%).

## Observability
- pino-http access log per request: method, path, status, duration ms, upstream, `correlationId`, `userId` (if authenticated). No bodies, no Authorization header.
- Warn logs: JWKS fetch failure, Redis unavailable (fail-open), 429s (sampled).
- `GET /health` → `{status, checks: {redis, jwks}}`; `jwks` = `UP` once keys have been fetched at least once. Upstream health is not aggregated (each service has its own `/health`).
