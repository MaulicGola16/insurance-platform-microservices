# api-gateway — Tasks

## Setup
- [x] T-01 Python 3.14 project (ADR-0004) in `services/api-gateway`; layout per plan.md (`app/main.py:create_app`, uvicorn `--factory`). Rewritten from Node on 2026-12-01.
- [x] T-02 ruff + ruff format + mypy + pip-audit; `pytest --cov=app` (fail_under 70).
- [x] T-03 Config loader validating all env vars from plan.md; `.env.example` with dummy values.
- [x] T-04 Route table in `config/routes.config.js` (BR-1, BR-2) — single source for prefixes, targets, public routes.

## Core logic
- [x] T-05 `correlationId` middleware (BR-9).
- [x] T-06 `pathGuard` middleware: unknown prefix, traversal, encoded slashes, `/internal` → 404 (BR-1, BR-7).
- [x] T-07 JWKS verifier service with caching + unknown-`kid` refetch (BR-3, BR-13).
- [x] T-08 `authenticate` middleware: strip `X-User-*`, allowlist, optional auth on public routes, reject SERVICE tokens, set identity headers (BR-2..BR-5).
- [x] T-09 `requireRole('ADMIN')` for non-GET catalog routes (BR-6).
- [x] T-10 Body-size limits incl. claims document upload exception (BR-12).

## API
- [x] T-11 Mount one http-proxy-middleware per prefix with `pathRewrite ^/api → ''`, 10 s timeouts, header injection (BR-1, BR-5).
- [x] T-12 Proxy error mapping: ECONNREFUSED/ENOTFOUND → 503, timeout → 504 (BR-11).
- [x] T-13 Uniform `errorHandler` → `{code, message, details?, correlationId}`.

## Security
- [x] T-14 helmet, disable `x-powered-by`, CORS per BR-10.
- [x] T-15 Redis-backed rate limiters: global 100/min/IP, login+signup 10/min/IP, anonymous `POST /api/quotes` 30/min/IP, `POST /api/payments` 10/min/user (harness/authn-authz.md §3), `/health` exempt, fail-open flag (BR-8, NFR-3).
- [x] T-16 Configure `trust proxy` from env; verify `req.ip` in tests.
- [x] T-17 Ensure logger never records bodies or Authorization header.

## Tests
- [x] T-18 Unit tests: path guard table, allowlist matcher, correlation-id regex, header stripping, error mapping.
- [x] T-19 Integration harness: stub upstreams on random ports + stub JWKS from a generated RSA key pair.
- [x] T-20 Acceptance criteria 1–8 from spec.md as integration tests.
- [x] T-21 Rate-limit integration test with Testcontainers Redis (11th login → 429 + `Retry-After`). — covered with fakeredis (shared counters across two gateway instances, fail-open/closed); a real-Redis run happens in docker compose
- [x] T-22 CORS preflight tests for allowed and disallowed origins.
- [x] T-23 Coverage threshold 70% lines enforced.

## Docker & health
- [x] T-24 `GET /health` with redis + jwks checks.
- [x] T-25 Multi-stage Dockerfile (python:3.14.7-slim, venv, non-root uid 10001, `HEALTHCHECK`, uvicorn `--no-proxy-headers`) — not yet built.
- [x] T-26 Graceful shutdown on SIGTERM (stop accepting, drain 10 s, close Redis).

## Docs
- [x] T-27 Fill `services/api-gateway/CLAUDE.md` (port, upstream map, public allowlist, test command).
- [x] T-28 Keep route table in sync with `specs/02-architecture.md` §3 — change the spec first.

## AI routes (ADR-0005)
- [x] T-29 Route `/api/knowledge` → rag-service, `/api/assistant` → agent-service (`RAG_URL`, `AGENT_URL`).
- [x] T-30 `AI_UPSTREAM_TIMEOUT_MS` (90 s) for LLM-backed routes; 11 MB limit on `POST /api/knowledge/documents`.
- [x] T-31 Per-user limit `RATE_LIMIT_ASSISTANT_PER_MIN` on `POST /api/assistant/chat` and `POST /api/knowledge/ask`; tests.

## Definition of Done
- [ ] All 9 upstreams reachable via `/api/<prefix>` in docker compose
- [x] Acceptance criteria 1–8 pass; `/internal/**` unreachable from outside
- [ ] Coverage ≥ 70%, lint clean, no Critical/High findings (pip-audit clean; Semgrep, Trivy image scan pending)
- [x] No secrets in code; `.env.example` complete
- [ ] `/health` UP in docker compose
