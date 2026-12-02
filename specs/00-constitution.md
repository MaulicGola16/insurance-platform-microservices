# 00 — Constitution

Non-negotiable rules for every service, contract, and line of code in this repo.
If a spec, plan, or task conflicts with this file, this file wins. Changing a rule here requires an ADR.

## 1. Service boundaries
1. **Database per service.** A service reads and writes only its own datastore. No cross-service joins, no shared schemas, no reading another service's tables "just this once". (ADR-0002)
2. **Sync = REST, async = events.** Synchronous calls go over HTTP/JSON described in `specs/contracts/openapi/`. State changes other services care about are published as events described in `specs/contracts/events/asyncapi.yaml`. (ADR-0003)
3. **Contracts first.** An endpoint or event is added to its contract file *before* it is implemented. Code that disagrees with the contract is a bug.
4. **Public traffic enters only through the api-gateway.** Service ports are not exposed outside the Docker network except for local debugging. `/internal/*` routes are never routed by the gateway.

## 2. Security
5. **Authenticated by default.** Every endpoint requires a valid JWT except:
   `POST /auth/signup`, `POST /auth/login`, `POST /auth/refresh`,
   `GET /catalog/**` (public browse), anonymous quoting (`POST /quotes`, `GET /quotes/{id}`, `POST /quotes/compare`),
   `GET /health` on each service, and `GET /.well-known/jwks.json` (unauthenticated but internal network only — not routed by the gateway).
6. **Authorization is RBAC + ownership.** Roles are `CUSTOMER`, `AGENT`, `ADMIN`.
   - CUSTOMER: only their own quotes, policies, payments, claims, notifications.
   - AGENT: data of customers assigned to them; cannot change products or premium rules.
   - ADMIN: manages products, plans, premium rules, users; approves/rejects claims.
   Ownership is enforced in the owning service, not only at the gateway.
   When a CUSTOMER asks for another customer's quote, policy, payment, claim or notification **by id**, return **404** (not 403) so existence isn't leaked. 403 is for role violations (and for staff — AGENT acting outside their assigned customers). This overrides any service spec that says otherwise.
7. **No secrets in code or git.** Secrets come from environment variables. `.env` is git-ignored; only `.env.example` with dummy values is committed. Gitleaks runs in CI.
8. **Validate all input** at the service boundary (DTO/schema validation). Never build SQL/shell commands by string concatenation.
9. **No PII in logs** (passwords, tokens, full card data, government IDs). Card data never reaches our services — the payment gateway (mocked locally) handles it.

## 3. Quality
10. **Minimum 70% line coverage** per service, enforced in CI. Business rules (premium calculation, state transitions, authorization checks) must have unit tests regardless of coverage.
11. **Every service exposes `GET /health`** and logs structured JSON with a `correlationId` propagated from the `X-Correlation-Id` header.
12. **Zero new Critical/High findings** from SonarQube, Semgrep, dependency scans, or Trivy on merge to `master`.
13. **Idempotency.** Money-moving endpoints accept an `Idempotency-Key` header; event consumers are idempotent (dedupe on `eventId`).

## 4. Data & money
14. Monetary amounts are integers in the **minor unit (paise)** with an ISO-4217 `currency` field (default `INR`). No floating point for money.
15. Timestamps are UTC, ISO-8601. IDs are UUIDv4 unless a human-readable number is specified (e.g. policy number).

## 5. Process
16. Workflow per service: `spec.md` (WHAT) → `plan.md` (HOW) → `tasks.md` (checklist) → code + tests.
17. Significant decisions are recorded as ADRs in `specs/adr/`.
