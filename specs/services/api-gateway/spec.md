# api-gateway — Spec

## Purpose
Single public entry point for both portals. Validates JWTs, routes `/api/**` to the owning service, applies rate limits and CORS, propagates a correlation id, and keeps internal endpoints unreachable from outside. It holds no business logic and no business data.

## Scope
| Feature | FR / NFR |
|---|---|
| Prefix routing to 7 upstream services | 02-architecture §3, FR-UI-1/2 |
| JWT validation (RS256 via cached JWKS) and public-route allowlist | constitution rule 5, NFR-3 |
| Identity header forwarding (`X-User-Id`, `X-User-Role`) | 02-architecture §4 |
| Coarse role check for catalog writes (ADMIN) | FR-CAT-2, FR-CAT-3 |
| Rate limiting (Redis-backed): 100 req/min/IP global, 10/min/IP login+signup, 30/min/IP anonymous quotes, 10/min/user payments — harness/authn-authz.md §3 | NFR-3 |
| Correlation id generation/propagation | NFR-4 |
| Block `/internal/**` | constitution rule 4 |
| CORS for the two portals | FR-UI-1/2 |

## Business rules
- **BR-1 Routing.** The gateway strips `/api` and forwards the rest unchanged:

  | Public prefix | Upstream (docker DNS) |
  |---|---|
  | `/api/auth/**` | `auth-service:3001` |
  | `/api/catalog/**` | `catalog-service:3002` |
  | `/api/quotes/**` | `quote-service:8001` |
  | `/api/policies/**` | `policy-service:8081` |
  | `/api/payments/**` | `payment-service:8082` |
  | `/api/claims/**` | `claims-service:8003` |
  | `/api/notifications/**` | `notification-service:8002` |
  | `/api/knowledge/**` | `rag-service:8004` (ADR-0005) |
  | `/api/assistant/**` | `agent-service:8005` (ADR-0005) |

  Any other path → 404 `NOT_FOUND`.
- **BR-2 Public allowlist** (no token required):
  `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/refresh`, `GET /api/catalog/**`, `POST /api/quotes`, `GET /api/quotes/{id}`, `POST /api/quotes/compare` (optional auth — JWT verified and forwarded if present), `GET /health`. Every other route requires a valid JWT.
- **BR-3 Token validation.** `Authorization: Bearer <jwt>`; verify RS256 signature against auth-service JWKS, `iss=insurance-auth`, `aud=insurance-platform`, `exp` (30 s clock skew). Tokens with `role=SERVICE` are rejected at the gateway (service tokens are for internal calls only).
- **BR-4 Optional auth on public routes.** If a public route carries a token, it is validated; invalid → 401 (no silent downgrade to anonymous); valid → identity headers forwarded.
- **BR-5 Identity headers.** Client-supplied `X-User-Id`, `X-User-Role` are always stripped; after successful validation the gateway sets them from `sub`/`role`. The original `Authorization` header is forwarded unchanged so services can re-verify.
- **BR-6 Coarse RBAC.** Non-GET requests to `/api/catalog/**` require `role=ADMIN` → else 403. All other authorization (roles + ownership) is enforced by the owning service.
- **BR-7 Internal routes.** After URL decoding and path normalisation, any request whose upstream path contains a segment `internal` at the start, or contains `..`, encoded slashes (`%2F`, `%5C`) or a double slash, is rejected with 404 `NOT_FOUND` (do not reveal existence).
- **BR-8 Rate limits.** Sliding/fixed window of 60 s per client IP, counters in Redis: 100 requests across all routes; additionally 10 requests on `POST /api/auth/login`; per user, 20 requests on `POST /api/assistant/chat` + `POST /api/knowledge/ask` (LLM cost, ADR-0005). Exceeding → 429 `RATE_LIMITED` with `Retry-After` and `RateLimit-*` headers. `/health` is exempt. If Redis is unavailable, behaviour follows `RATE_LIMIT_FAIL_OPEN` (default true locally; logged as warning).
- **BR-9 Correlation id.** Accept an incoming `X-Correlation-Id` if it matches `^[A-Za-z0-9-]{8,64}$`, else generate a UUIDv4. Forward upstream and return it on every response, including errors.
- **BR-10 CORS.** Allow origins from config (default `http://localhost:5173`, `http://localhost:5174`), methods GET/POST/PUT/PATCH/DELETE/OPTIONS, request headers `Authorization, Content-Type, Idempotency-Key, X-Correlation-Id`, expose `X-Correlation-Id, Retry-After`, credentials false.
- **BR-11 Upstream failures.** Connection refused/DNS failure → 503 `SERVICE_UNAVAILABLE`; no response within 10 s (90 s for `/api/knowledge/**` and `/api/assistant/**`, which wait on the LLM) → 504 `GATEWAY_TIMEOUT`. Upstream error bodies pass through unchanged.
- **BR-12 Body limits.** Requests are streamed; max body 1 MB, except `POST /api/claims/{id}/documents` and `POST /api/knowledge/documents` up to 11 MB (10 MB file + multipart overhead) → else 413 `PAYLOAD_TOO_LARGE`.
- **BR-13 JWKS cache.** Keys cached for 10 min; an unknown `kid` triggers one refetch (cool-down 30 s). If JWKS cannot be fetched and no cached key matches → 503 `SERVICE_UNAVAILABLE` for protected routes.

## API
The gateway has no contract of its own; it exposes the union of the per-service contracts under `/api`:
[auth](../../contracts/openapi/auth.yaml) · [catalog](../../contracts/openapi/catalog.yaml) · [quote](../../contracts/openapi/quote.yaml) · [policy](../../contracts/openapi/policy.yaml) · [payment](../../contracts/openapi/payment.yaml) · [notification](../../contracts/openapi/notification.yaml) · [claims](../../contracts/openapi/claims.yaml)

| Method | Path | Roles | Notes |
|---|---|---|---|
| POST | `/api/auth/signup`, `/api/auth/login`, `/api/auth/refresh` | public | login limited 10/min/IP |
| * | `/api/auth/**` (other) | authenticated | |
| GET | `/api/catalog/**` | public | optional auth (BR-4) |
| POST/PUT/PATCH | `/api/catalog/**` | ADMIN | BR-6 |
| POST | `/api/quotes` | public | optional auth (BR-4) |
| GET | `/api/quotes/{id}` | public | optional auth (BR-4) |
| POST | `/api/quotes/compare` | public | optional auth (BR-4) |
| * | `/api/quotes/**` (other) | authenticated | |
| * | `/api/policies/**`, `/api/payments/**`, `/api/claims/**`, `/api/notifications/**`, `/api/knowledge/**`, `/api/assistant/**` | authenticated | service enforces role/ownership |
| GET | `/health` | public | gateway's own health |
| * | `/api/**/internal/**`, unknown prefixes | – | 404 (BR-7, BR-1) |

## Events
None published or consumed.

## Error cases
All errors use `{code, message, details?, correlationId}`.

| Condition | HTTP | code |
|---|---|---|
| Unknown route or blocked internal/traversal path | 404 | `NOT_FOUND` |
| Missing/malformed/expired/invalid-signature token on protected route; invalid token on public route; SERVICE token | 401 | `UNAUTHENTICATED` |
| Non-ADMIN write to catalog | 403 | `FORBIDDEN` |
| Body over limit | 413 | `PAYLOAD_TOO_LARGE` |
| Rate limit exceeded | 429 | `RATE_LIMITED` |
| Upstream unreachable, or JWKS unavailable with no cached key | 503 | `SERVICE_UNAVAILABLE` |
| Upstream timeout (10 s) | 504 | `GATEWAY_TIMEOUT` |
| CORS preflight from non-allowed origin | 403 | (no CORS headers; browser blocks) |

## Acceptance criteria
1. **Given** no token, **when** `GET /api/catalog/products`, **then** the request reaches catalog-service as `GET /catalog/products` and returns 200.
2. **Given** no token, **when** `GET /api/policies`, **then** 401 `UNAUTHENTICATED` and the upstream is not called.
3. **Given** a valid CUSTOMER token and a forged `X-User-Role: ADMIN` header, **when** `GET /api/policies`, **then** upstream receives `X-User-Role: CUSTOMER` and `X-User-Id = sub`.
4. **Given** a valid CUSTOMER token, **when** `POST /api/catalog/products`, **then** 403 `FORBIDDEN`.
5. **Given** any client, **when** `GET /api/quotes/../internal/quotes/x` or `/api/policies/%2e%2e/internal/policies/x`, **then** 404 and no upstream call.
6. **Given** one IP, **when** it sends 11 `POST /api/auth/login` within a minute, **then** the 11th returns 429 with `Retry-After`.
7. **Given** a request without `X-Correlation-Id`, **then** the response and the upstream request carry the same generated UUID.
8. **Given** a token signed with a rotated key, **when** its `kid` isn't cached, **then** the gateway refetches JWKS once and accepts it.

## Out of scope
Response caching, request aggregation/BFF endpoints, WAF rules, mTLS between services, API keys for third parties, per-user (vs per-IP) quotas.
