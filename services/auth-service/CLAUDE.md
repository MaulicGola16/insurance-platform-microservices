# auth-service

Single source of identity: signup/login, RS256 JWTs + JWKS, refresh rotation, AGENT/ADMIN management, customer→agent assignment, service tokens.

- **Port:** 3001 · **DB:** PostgreSQL `auth_db` (Alembic in `alembic/`) · **Stack:** Python 3.14, FastAPI, SQLAlchemy 2 async + asyncpg, PyJWT, bcrypt (ADR-0004)
- **Skill:** `.claude/skills/auth-service/SKILL.md` · Conventions: root `CLAUDE.md` · Reference patterns: `services/quote-service`

## Commands
```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # bin/ on Linux
python -m app.keys ./keys                 # once: RSA key pair into ./keys (git-ignored)
alembic upgrade head                      # needs DATABASE_URL
python -m app.seed                        # demo users (local only)
uvicorn app.main:app_from_env --factory --reload --port 3001
pytest --cov=app                          # unit + integration on REAL Postgres (auto initdb cluster or TEST_DATABASE_URL); gate 70%
ruff check . && ruff format --check . && mypy app && pip-audit -r requirements.txt
```

## Endpoints — contract: `specs/contracts/openapi/auth.yaml`
| Method | Path | Roles |
|---|---|---|
| POST | `/auth/signup`, `/auth/login`, `/auth/refresh` | public |
| POST | `/auth/logout` · GET `/auth/me` | any authenticated user (not SERVICE) |
| GET/POST | `/auth/users` | ADMIN |
| GET | `/auth/users/{userId}` | ADMIN; AGENT (assigned customers); self |
| PATCH | `/auth/users/{userId}` | ADMIN (ACTIVE / DISABLED) |
| PUT | `/auth/users/{userId}/agent` | ADMIN |
| GET | `/auth/agents/me/customers` | AGENT |
| GET | `/.well-known/jwks.json` | public, internal network only |
| POST | `/internal/token` | service clients (client credentials) |
| GET | `/internal/users/{userId}` | SERVICE token |
| GET | `/health` | public |

## Demo data (`python -m app.seed` or `SEED_ON_START=true`) — password `Demo@12345`, local only
| User | id | Role |
|---|---|---|
| admin@example.local | a0000000-0000-4000-8000-000000000001 | ADMIN |
| agent@example.local | a0000000-0000-4000-8000-000000000002 | AGENT |
| asha@example.local | c0000000-0000-4000-8000-000000000001 | CUSTOMER (assigned to the agent) |
| ravi@example.local | c0000000-0000-4000-8000-000000000002 | CUSTOMER |

## Rules most likely to be gotten wrong
- **BR-1** Signup always creates `CUSTOMER`; a `role` in the body is accepted but ignored (AC1).
- **BR-5** Unknown email / wrong password / DISABLED → identical 401 `INVALID_CREDENTIALS`; dummy bcrypt for unknown emails.
- **BR-6** 5th consecutive failure → `LOCKED` 15 min (423 `ACCOUNT_LOCKED`); success resets the counter.
- **BR-7** Claims `sub, role, email, agentId?, iss, aud, iat, exp, jti`; header `kid`.
- **BR-8** Refresh tokens opaque, SHA-256 stored, single use; reuse revokes **all** of the user's tokens.
- **BR-13** DISABLED revokes refresh tokens; ACTIVE clears lockout; ADMIN can't disable self.

## Gotchas
- Time comes from the injected clock (`Deps(clock=...)`); token `exp` is checked against it, not wall time.
- DB errors map to 503 via handlers registered for specific exception classes — a bare `Exception` handler is re-raised by Starlette.
- Email validation is a simple regex (not email-validator), so `*.local` demo addresses work.
- Never pipe `pg_ctl` output in tests (Windows hang); stop local servers with `taskkill /T`.
- Private key is a mounted PEM (`JWT_PRIVATE_KEY_PATH`) — never commit `keys/`.

**Before coding:** read `specs/services/auth-service/{spec,plan,tasks}.md`.
