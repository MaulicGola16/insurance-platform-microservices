# auth-service — Spec

## Purpose
Single source of identity for the platform: registers customers, authenticates users, issues and revokes JWTs (RS256), publishes the public keys (JWKS) used by the gateway and every service, and manages AGENT/ADMIN accounts and customer→agent assignment.

## Scope
| Feature | FR |
|---|---|
| Customer self-signup (role CUSTOMER) | FR-AUTH-1 |
| Login → access token (15 min) + refresh token (7 days) | FR-AUTH-2 |
| Refresh (rotation) and logout (revoke) | FR-AUTH-3 |
| ADMIN creates AGENT/ADMIN users, lists users, enables/disables accounts | FR-AUTH-4 |
| ADMIN assigns a customer to an agent; AGENT lists assigned customers | FR-AUTH-4, supports FR-QUO-5 / FR-POL-4 |
| Account lockout after 5 failed logins for 15 min | FR-AUTH-5 |
| JWKS endpoint; service (client-credentials) tokens for `/internal/**` calls | 02-architecture §4 |

## Business rules
- **BR-1** Signup always creates role `CUSTOMER`; `role` in the request body is never honoured. AGENT/ADMIN are created only by an ADMIN.
- **BR-2** Email is trimmed and lower-cased before storage and lookup; it is unique across all users.
- **BR-3** Password policy: ≥ 10 chars with at least one upper-case, one lower-case letter and one digit. Stored only as a bcrypt hash (cost ≥ 12).
- **BR-4** Signup requires `dateOfBirth`; the customer must be ≥ 18 years old on the signup date. `phone`, if given, must be E.164.
- **BR-5** Login failures return the same `INVALID_CREDENTIALS` response for unknown email, wrong password and `DISABLED` accounts (no user enumeration). A dummy hash comparison runs for unknown emails to keep timing constant.
- **BR-6** Each failed login increments `failedLoginCount`; on the 5th consecutive failure the account becomes `LOCKED` with `lockedUntil = now + 15 min`. While locked, login returns `423 ACCOUNT_LOCKED`. After `lockedUntil` passes, the next successful login sets status `ACTIVE`. Any successful login resets the counter.
- **BR-7** Access token: RS256 JWT, 15 min, header `kid`; claims `sub`, `role`, `email`, `agentId` (only for customers with an assigned agent), `iss=insurance-auth`, `aud=insurance-platform`, `iat`, `exp`, `jti`.
- **BR-8** Refresh token: opaque 256-bit random value, stored only as SHA-256 hash, valid 7 days, **single use** — refresh rotates it. Presenting an already-revoked refresh token revokes all of that user's refresh tokens (reuse detection) and returns 401.
- **BR-9** Refresh fails with 401 if the user is no longer `ACTIVE`.
- **BR-10** Logout revokes the given refresh token if it belongs to the caller; it always returns 204 (idempotent, no information leak).
- **BR-11** Assignment: target must be a `CUSTOMER`, `agentId` must be an `ACTIVE` `AGENT`; `agentId: null` unassigns. Existing access tokens keep the old `agentId` claim until they expire (≤ 15 min).
- **BR-12** Visibility: ADMIN sees all users; AGENT sees self and assigned customers; CUSTOMER sees only self (`/auth/me`).
- **BR-13** Setting status `DISABLED` revokes all the user's refresh tokens. Setting `ACTIVE` clears `lockedUntil` and `failedLoginCount` (admin unlock). An ADMIN cannot disable their own account.
- **BR-14** Service tokens: `POST /internal/token` with a configured `clientId` + secret returns a JWT with `sub=<clientId>`, `role=SERVICE`, TTL 5 min. Only reachable on the Docker network (gateway never routes `/internal/**`).
- **BR-15** On first start, if no ADMIN exists, a bootstrap ADMIN is created from env vars; if they are unset, none is created and a warning is logged.

## API
Contract: [`specs/contracts/openapi/auth.yaml`](../../contracts/openapi/auth.yaml). Public path = `/api` + path below (via gateway).

| Method | Path | Roles | Notes |
|---|---|---|---|
| POST | `/auth/signup` | public | BR-1..4; returns tokens (201) |
| POST | `/auth/login` | public | BR-5..7; gateway limits 10/min/IP |
| POST | `/auth/refresh` | public | BR-8, BR-9 |
| POST | `/auth/logout` | any authenticated | BR-10 |
| GET | `/auth/me` | any authenticated | current profile |
| GET | `/auth/users` | ADMIN | filter `role`, paginated |
| POST | `/auth/users` | ADMIN | create AGENT/ADMIN |
| GET | `/auth/users/{userId}` | ADMIN; AGENT (assigned customers); self | BR-12 |
| PATCH | `/auth/users/{userId}` | ADMIN | status ACTIVE/DISABLED, BR-13 |
| PUT | `/auth/users/{userId}/agent` | ADMIN | BR-11 |
| GET | `/auth/agents/me/customers` | AGENT | paginated |
| GET | `/.well-known/jwks.json` | public (internal network) | public keys |
| POST | `/internal/token` | service clients | BR-14; not routed by gateway |
| GET | `/internal/users/{userId}` | SERVICE token | contact data (email, phone, fullName) for notification-service; not routed by gateway |
| GET | `/health` | public | |

## Events
None published or consumed (v1). User data other services need travels in the JWT.

## Error cases
| Condition | HTTP | code |
|---|---|---|
| Body fails validation / weak password / under 18 | 400 | `VALIDATION_ERROR` |
| Email already registered | 409 | `EMAIL_TAKEN` |
| Wrong email/password, or account disabled | 401 | `INVALID_CREDENTIALS` |
| Account locked | 423 | `ACCOUNT_LOCKED` |
| Missing/invalid/expired access token | 401 | `UNAUTHENTICATED` |
| Invalid, expired, revoked or reused refresh token | 401 | `INVALID_REFRESH_TOKEN` |
| Role not allowed / not assigned / self-disable | 403 | `FORBIDDEN` |
| User not found | 404 | `NOT_FOUND` |
| Assignment target not CUSTOMER or agent not ACTIVE AGENT | 422 | `INVALID_ASSIGNMENT` |
| Unknown service client / wrong secret | 401 | `INVALID_CLIENT` |
| Database unavailable | 503 | `SERVICE_UNAVAILABLE` |

## Acceptance criteria
1. **Given** a new email, **when** a visitor signs up with valid data, **then** 201 returns tokens and a user with role `CUSTOMER`, even if the body contained `role: ADMIN`.
2. **Given** an existing user, **when** they log in with correct credentials, **then** the access token verifies against `/.well-known/jwks.json` and contains `sub`, `role`, `iss`, `aud`, `exp` = iat + 900.
3. **Given** 5 consecutive wrong passwords, **when** the user logs in a 6th time with the correct password within 15 min, **then** 423 `ACCOUNT_LOCKED`; after 15 min the correct password succeeds.
4. **Given** a refresh token already used once, **when** it is presented again, **then** 401 and all the user's refresh tokens are revoked.
5. **Given** an ADMIN, **when** they assign customer C to agent A, **then** C's next login token has `agentId = A` and `GET /auth/agents/me/customers` as A includes C.
6. **Given** an AGENT, **when** they request a customer not assigned to them, **then** 403 `FORBIDDEN`.
7. **Given** a CUSTOMER token, **when** calling `POST /auth/users`, **then** 403.
8. **Given** a disabled user, **when** they refresh, **then** 401, and login returns 401 `INVALID_CREDENTIALS`.

## Out of scope
Email verification, password reset, MFA, social login, KYC, key rotation automation (manual `kid` rotation only), audit-log service.
