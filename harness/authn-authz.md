# Authentication & Authorization

## 1. Authentication (who are you)
| Item | Rule |
|---|---|
| Issuer | auth-service only |
| Algorithm | RS256; key pair per environment, `kid` in header; JWKS at `GET /.well-known/jwks.json` |
| Access token | 15 min; claims `sub`, `role`, `email`, `agentId?`, `iss=insurance-auth`, `aud=insurance-platform`, `iat`, `exp`, `jti` |
| Refresh token | 7 days, opaque, stored hashed, **rotated** on every use; reuse of a revoked token revokes the whole family |
| Passwords | bcrypt cost 12; min 10 chars with upper, lower, digit |
| Lockout | 5 failed logins → `LOCKED` for 15 min |
| Service-to-service | `POST /internal/token` (client credentials) → 5-min JWT with `role=SERVICE`, `sub=<service-name>`; required on `/internal/**` |

### Verification
1. **Gateway** validates signature (cached JWKS, refresh on unknown `kid`), `exp`, `iss`, `aud`; rejects with 401. Forwards `Authorization`, `X-User-Id`, `X-User-Role`, `X-Correlation-Id`.
2. **Each service re-verifies** the JWT with the same JWKS (defense in depth). Services never trust `X-User-*` headers alone.
3. Clock skew tolerance: 30 s.

## 2. Authorization (what may you do) — RBAC + ownership
| Resource / action | CUSTOMER | AGENT | ADMIN |
|---|---|---|---|
| Browse catalog | ✅ (public) | ✅ | ✅ |
| Create/edit products, plans, premium rules | ❌ | ❌ | ✅ |
| Create quote | ✅ own | ✅ for assigned customer | ✅ |
| View/save quotes | own | assigned customers | all |
| Buy policy | own | for assigned customer | ❌ (not a sales role) |
| View policies | own | assigned customers | all |
| Cancel policy | own | ❌ | ✅ |
| Pay premium | own | ❌ | ❌ |
| View payments | own | assigned customers | all |
| Refund | ❌ | ❌ | ✅ |
| File claim / upload docs | own active policy | ❌ | ❌ |
| View claims | own | assigned customers | all |
| Approve/reject/pay claim | ❌ | ❌ | ✅ |
| Manage users, assign agents | ❌ | ❌ | ✅ |
| View notifications | own | own | all |

**Ownership rule:** "own" = `resource.customerId == jwt.sub`. "Assigned" = `resource.customerId` is in the agent's customer list — services resolve this from the resource's stored `agentId` (set at creation from the customer's JWT `agentId`) — no cross-service lookup on each request.

Return **404 (not 403)** when a CUSTOMER requests another customer's resource by id, to avoid leaking existence. Return 403 for role violations.

## 3. Rate limits (gateway, Redis-backed)
| Scope | Limit |
|---|---|
| Per IP, all routes | 100 req/min |
| `POST /api/auth/login`, `/signup` | 10 req/min per IP |
| `POST /api/quotes` anonymous | 30 req/min per IP |
| `POST /api/payments` | 10 req/min per user |

## 4. Implementation per stack
- **Node (NestJS/Express):** `jose` for JWKS + verify; `@Roles()` guard / middleware; ownership checks in service layer.
- **Python (FastAPI):** `PyJWT[crypto]` + cached `PyJWKClient`; `Depends(require_role(...))`; ownership checks in service layer.
- **Java (Spring Boot):** `spring-boot-starter-oauth2-resource-server` with `jwk-set-uri`; `@PreAuthorize("hasRole('ADMIN')")`; ownership in service layer.

## 5. Required tests
For every protected endpoint: no token → 401; wrong role → 403; other customer's resource → 404; correct owner → 2xx; ADMIN → 2xx where allowed.
