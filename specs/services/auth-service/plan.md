# auth-service — Plan

## Stack & libraries (ADR-0004 — rewritten from NestJS to Python)
| Concern | Choice |
|---|---|
| Runtime | Python 3.14 |
| Framework | FastAPI 0.163 / Starlette 1.10, Uvicorn 0.54 (`uvicorn app.main:app_from_env --factory`) |
| Persistence | SQLAlchemy 2.1 async + asyncpg 0.32; Alembic 1.20 migrations (`alembic upgrade head` at container start) |
| Validation | Pydantic 2.14 models with `extra="forbid"`; email = simple regex (email-validator rejects `*.local` demo domains) |
| Hashing | bcrypt 5.0 (cost from env, default 12; run in a thread) |
| JWT / JWKS | PyJWT 2.15 + cryptography 50 (RS256, `kid`; `exp` checked against the injected clock) |
| Logging | structlog 26 JSON + pure-ASGI correlation-id/access-log middleware (no bodies, no tokens); 100 kB body limit |
| Tests | pytest 9 + pytest-asyncio on **real PostgreSQL** (throwaway initdb cluster or `TEST_DATABASE_URL`), httpx ASGITransport, openapi-core contract checks |
| Lint | ruff (incl. bandit `S`), mypy, pip-audit |

## Folder layout
```
services/auth-service/
├── app/main.py              # create_app(settings, Deps) + app_from_env
├── app/core/                # config, errors, logging, keys
├── app/api/                 # routes.py, deps.py (principal, roles)
├── app/services/            # tokens.py (Passwords, Tokens), auth_service.py
├── app/models/user.py       # User, RefreshToken
├── app/schemas/auth.py
├── app/seed.py, app/keys.py # demo users; RSA key generator
├── alembic/ + alembic.ini
├── tests/{unit,integration}/ + conftest.py
├── Dockerfile, requirements.txt, requirements-dev.txt, pyproject.toml
└── .env.example
```

## Data design (PostgreSQL `auth_db`, Alembic)
**users**
| column | type | constraints |
|---|---|---|
| id | uuid | PK, default gen_random_uuid() |
| email | varchar(254) | NOT NULL, UNIQUE (stored lower-case) |
| password_hash | varchar(100) | NOT NULL |
| full_name | varchar(100) | NOT NULL |
| phone | varchar(16) | NULL |
| date_of_birth | date | NULL |
| role | enum `user_role` (CUSTOMER, AGENT, ADMIN) | NOT NULL |
| assigned_agent_id | uuid | NULL, FK → users(id) ON DELETE SET NULL |
| status | enum `user_status` (ACTIVE, LOCKED, DISABLED) | NOT NULL default ACTIVE |
| failed_login_count | int | NOT NULL default 0 |
| locked_until | timestamptz | NULL |
| created_at / updated_at | timestamptz | NOT NULL |

Checks: `assigned_agent_id IS NULL OR role = 'CUSTOMER'`; `date_of_birth IS NOT NULL OR role <> 'CUSTOMER'`.
Indexes: `users(email)` unique, `users(assigned_agent_id)`, `users(role)`.

**refresh_tokens**
| column | type | constraints |
|---|---|---|
| id | uuid | PK |
| user_id | uuid | NOT NULL FK → users ON DELETE CASCADE |
| token_hash | char(64) | NOT NULL UNIQUE (SHA-256 hex) |
| expires_at | timestamptz | NOT NULL |
| revoked_at | timestamptz | NULL |
| replaced_by_id | uuid | NULL (rotation chain) |
| created_at | timestamptz | NOT NULL |

Indexes: `token_hash` unique, `(user_id, revoked_at)`. A daily job deletes rows expired > 30 days.

## Key flows
**Signup** 1) validate DTO (BR-3, BR-4) 2) lower-case email, check uniqueness 3) bcrypt hash 4) insert user role CUSTOMER 5) issue tokens (as login step 5) → 201.

**Login** 1) find user by email; if absent → dummy bcrypt compare → 401 2) if `LOCKED` and `lockedUntil > now` → 423 3) if `DISABLED` → 401 4) compare password; on failure increment counter in a transaction, lock at 5 → 401 (or 423 on the locking attempt) 5) on success reset counter, status ACTIVE, sign access JWT, create refresh token (store hash) → 200.

**Refresh** 1) hash presented token, look up 2) not found / expired → 401 3) already revoked → revoke all user tokens (reuse) → 401 4) user not ACTIVE → 401 5) in one transaction revoke old, insert new with `replaced_by_id` → 200 new pair.

**Assign agent** 1) ADMIN guard 2) load customer + agent 3) validate BR-11 → 422 4) update `assigned_agent_id` → 200.

**Service token** 1) look up `clientId` in `SERVICE_CLIENT_SECRETS` 2) constant-time compare (SHA-256 digests + `timingSafeEqual`) 3) sign JWT `role=SERVICE`, `aud=insurance-platform`, TTL 300 s.

**Contact lookup** `GET /internal/users/{id}` — `@Roles('SERVICE')`; returns id, email, phone, fullName, role, assignedAgentId, status.

## Security implementation
- **Keys:** RSA-2048 key pair loaded from `JWT_PRIVATE_KEY_PATH` (PEM, mounted file, git-ignored). `python -m app.keys <dir>` generates dev keys. Public key exported as JWK with `kid`, `alg=RS256`, `use=sig`.
- **JwtGuard:** verifies own tokens with the local public key (same claims checks as gateway: `iss`, `aud`, `exp`); applied globally, `@Public()` decorator opts out signup/login/refresh/jwks/health/internal-token.
- **RolesGuard:** `@Roles('ADMIN')` etc.; ownership checks (BR-12) in `UsersService`, not in controllers.
- **Validation:** global ValidationPipe whitelist + `forbidNonWhitelisted`; DTOs mirror `auth.yaml` schemas. Exception: signup DTO declares `role` with `@Allow()` and the service ignores it, so a body with `role: ADMIN` still gets 201 CUSTOMER (spec AC1).
- **Passwords/tokens never logged:** pino `redact: ['req.body.password', 'req.body.refreshToken', 'req.body.clientSecret', 'req.headers.authorization']`.
- **Rate limiting:** primary at gateway (10/min login); lockout (BR-6) protects per account.
- SQLAlchemy parameterised queries only; no raw SQL string building.

## Integrations
- Sync: none outbound. Inbound callers: gateway (JWKS), all services (JWKS + `/internal/token`).
- Messaging: none.

## Configuration
| Variable | Example (dummy) | Purpose |
|---|---|---|
| PORT | 3001 | HTTP port |
| DATABASE_URL | postgresql+asyncpg://auth_svc:changeme-auth@localhost:5432/auth_db | SQLAlchemy/asyncpg connection |
| JWT_PRIVATE_KEY_PATH | ./keys/dev-private.pem | RS256 signing key (file, git-ignored) |
| JWT_KEY_ID | dev-key-1 | `kid` header / JWKS |
| JWT_ISSUER | insurance-auth | `iss` claim |
| JWT_AUDIENCE | insurance-platform | `aud` claim |
| ACCESS_TOKEN_TTL_SECONDS | 900 | access token lifetime |
| REFRESH_TOKEN_TTL_DAYS | 7 | refresh token lifetime |
| BCRYPT_COST | 12 | hash cost |
| LOCKOUT_THRESHOLD | 5 | failed logins before lock |
| LOCKOUT_MINUTES | 15 | lock duration |
| SERVICE_CLIENT_SECRETS | policy-service=changeme-policy-client,notification-service=changeme-notification-client | allowed service clients (`clientId=secret` pairs) |
| SERVICE_TOKEN_TTL_SECONDS | 300 | service token lifetime |
| BOOTSTRAP_ADMIN_EMAIL | admin@example.local | bootstrap admin (BR-15, FR-AUTH-6) |
| BOOTSTRAP_ADMIN_PASSWORD | ChangeMe12345 | bootstrap admin password (local only) |
| LOG_LEVEL | info | pino level |

## Testing strategy
- **Unit (Jest):** password policy, age ≥ 18, lockout counter/unlock timing (fake timers), token claims, refresh rotation + reuse detection, ownership rules (BR-12), assignment validation (BR-11), self-disable guard.
- **Integration (supertest + Testcontainers Postgres):** every endpoint in `auth.yaml` incl. error codes; migrations applied fresh per suite.
- **Contract:** validate responses against `auth.yaml` with openapi-core.
- **Gate:** `pytest --cov=app` with `fail_under = 70` in pyproject; CI fails below.

## Observability
- pino JSON logs with `correlationId` (from `X-Correlation-Id`, generated if absent), `userId` when known; redaction as above.
- Log events: `login.success`, `login.failed` (no email in clear — hash or user id only), `account.locked`, `refresh.reuse_detected` (warn).
- `GET /health`: `SELECT 1` + key loaded → `{status, checks: {database, signingKey}}`.
