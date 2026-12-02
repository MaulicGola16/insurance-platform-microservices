# auth-service — Tasks (Python / FastAPI — ADR-0004)

## Setup
- [x] T-01 FastAPI project in `services/auth-service` (Python template: `app/{api,core,models,schemas,services}`); NestJS code removed.
- [x] T-02 ruff, ruff format, mypy, pytest + coverage config in `pyproject.toml`.
- [x] T-03 pydantic-settings config validating all env vars; fail fast; `.env.example` with dummy values.
- [x] T-04 Dev key script `python -m app.keys <dir>` (RSA-2048 PEM, git-ignored).

## Data
- [x] T-05 Alembic migration: `users`, `refresh_tokens`, enums, FKs, the two CHECK constraints, indexes.
- [x] T-06 Bootstrap ADMIN from env if none exists (BR-15).
- [x] T-07 Daily purge of refresh tokens expired > 30 days.
- [x] T-07b Demo seed `python -m app.seed` / `SEED_ON_START` (admin, agent, asha → agent, ravi; password `Demo@12345`, local only).

## Core logic
- [x] T-08 Password policy (BR-3), bcrypt hash/verify, dummy verify for unknown users (BR-5).
- [x] T-09 Access JWT claims (BR-7); refresh create/rotate/revoke with reuse detection (BR-8).
- [x] T-10 Lockout counter, lock at threshold, new streak after expiry (BR-6).
- [x] T-11 Signup (BR-1, BR-2, BR-4), login, refresh (BR-9), logout (BR-10).
- [x] T-12 Users: list/get with visibility (BR-12), create AGENT/ADMIN, status (BR-13), assign agent (BR-11), agent's customers.
- [x] T-13 Service tokens with constant-time secret compare (BR-14).

## API & security
- [x] T-14 Pydantic models mirroring `auth.yaml` (`extra="forbid"`; signup `role` accepted but ignored).
- [x] T-15 `/auth/signup|login|refresh|logout|me`.
- [x] T-16 `/auth/users`, `/auth/users/{id}`, `/auth/users/{id}/agent`, `/auth/agents/me/customers`.
- [x] T-17 `/.well-known/jwks.json`, `/internal/token`, `/internal/users/{id}` (SERVICE only).
- [x] T-18 Error handlers → `{code, message, details?, correlationId}`; DB errors → 503 `SERVICE_UNAVAILABLE`.
- [x] T-19 Bearer → Principal dependency; role dependencies; SERVICE tokens rejected on user routes.
- [x] T-20 Unknown fields rejected; 100 kB body limit (413); correlation id; no bodies/tokens logged.

## Tests
- [x] T-22 Unit tests (config, age, keys, purge, bootstrap, seed, clock-driven expiry).
- [x] T-23 Integration tests on real PostgreSQL for every endpoint and error row.
- [x] T-24 Contract checks against `auth.yaml` (openapi-core).
- [x] T-25 Acceptance criteria 1–8.
- [x] T-26 Coverage ≥ 70% (97%).

## Docker & health
- [x] T-27 `GET /health` → `{status, checks: {database, signingKey}}`.
- [x] T-28 Multi-stage Dockerfile (python:3.14.7-slim, non-root, `alembic upgrade head && uvicorn`); image builds.

## Docs
- [x] T-29 `services/auth-service/CLAUDE.md` and `.claude/skills/auth-service/SKILL.md` updated.
- [x] T-30 Contract unchanged (`auth.yaml`).

## Definition of Done
- [x] All endpoints in `auth.yaml` implemented; contract checks pass
- [x] Acceptance criteria 1–8 pass
- [x] Coverage ≥ 70%; ruff, mypy, pip-audit clean (Semgrep/Gitleaks not installed)
- [x] No secrets or keys committed; `.env.example` complete
- [ ] Container starts via docker compose and `/health` is UP (compose wiring owned by the coordinator)
