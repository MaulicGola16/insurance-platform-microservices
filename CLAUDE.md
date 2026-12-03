# Insurance Platform — Agent Context

Microservices insurance platform: customers browse plans, get quotes, buy policies, pay premiums, file claims; admins/agents manage products, premium rules, policies and claims. Built spec-first (SDD).

## Read before you code
1. `specs/00-constitution.md` — non-negotiable rules. It wins every conflict.
2. `specs/02-architecture.md` — ports, routing, auth flow, sync calls, events.
3. `specs/03-domain-model.md` — entities, premium formula, state machines.
4. For the service you're touching: `specs/services/<service>/spec.md` (WHAT) → `plan.md` (HOW) → `tasks.md` (checklist), plus `services/<service>/CLAUDE.md`.
5. Contracts: `specs/contracts/openapi/<svc>.yaml`, `specs/contracts/events/asyncapi.yaml`.
6. Security & tooling rules: `harness/*.md`.

Do not invent endpoints, fields or events. If something is missing, **update the contract/spec first**, then code. Significant decisions → new ADR in `specs/adr/`.

## Services
Stack (ADR-0004): **every backend service is Python 3.14 + FastAPI**, **PostgreSQL is the only database**, React + TypeScript for the portals. Reference implementation: `services/quote-service`.

| Service | Port | Stack | Datastore | Folder |
|---|---|---|---|---|
| customer-portal | 5173 | React + TS (Vite) | – | `frontend/customer-portal` |
| admin-portal | 5174 | React + TS (Vite) | – | `frontend/admin-portal` |
| api-gateway | 8080 | Python / FastAPI (httpx proxy) | Redis DB 1 (rate limit) | `services/api-gateway` |
| auth-service | 3001 | Python / FastAPI | PostgreSQL `auth_db` | `services/auth-service` |
| catalog-service | 3002 | Python / FastAPI | PostgreSQL `catalog_db` | `services/catalog-service` |
| quote-service | 8001 | Python / FastAPI | Redis + PostgreSQL `quote_db` | `services/quote-service` |
| notification-service | 8002 | Python / FastAPI + worker | PostgreSQL `notification_db` | `services/notification-service` |
| claims-service (optional) | 8003 | Python / FastAPI | PostgreSQL `claims_db` | `services/claims-service` |
| policy-service | 8081 | Python / FastAPI | PostgreSQL `policy_db` | `services/policy-service` |
| payment-service | 8082 | Python / FastAPI | PostgreSQL `payment_db` | `services/payment-service` |
| rag-service | 8004 | Python / FastAPI + Azure OpenAI | PostgreSQL `rag_db` + pgvector | `services/rag-service` |
| agent-service | 8005 | Python / FastAPI + Azure OpenAI (tools) | PostgreSQL `agent_db` | `services/agent-service` |
| kyc-service | 8006 | Python / FastAPI + Azure OpenAI (vision) | PostgreSQL `kyc_db` + Blob | `services/kyc-service` |

KYC + cover eligibility: ADR-0008. AI guardrails (shared `ai_guardrails.py` / `guardrail_events.py`, keep copies identical — `python scripts/check-shared-modules.py`): ADR-0009.
AI (ADR-0005): Azure OpenAI on Microsoft Foundry via `AZURE_OPENAI_*` env vars (root `.env`); empty endpoint → deterministic local fallback, which is what all tests use. Never call Azure from tests.
Infra: PostgreSQL + pgvector (host port 55432 → avoids a local PG on 5432), Redis 6379, RabbitMQ 5672 (UI 15672), MailHog SMTP 1025 (UI 8025).
Public traffic: `http://localhost:8080/api/<service-prefix>/...` only.

## Run locally
```bash
cp .env.example .env                       # fill dummy local values; never commit .env
docker compose -f infra/docker-compose.yml --env-file .env up -d --build
./scripts/create-ai-databases.sh           # once, only if your Postgres volume predates ADR-0005; then re-run `up -d`
./scripts/run-all-local.sh                 # alternative: run services on host
```
Per-service test commands:
- Python: `pytest --cov=app` · lint `ruff check .`
- Frontend: `npm test` (Vitest) · `npm run lint`
Security scans: `./scripts/scan-all.sh`.

## Conventions (all services)
- **Layout:** follow the service template in its `CLAUDE.md` / `.claude/skills/<svc>/SKILL.md`. Controllers stay thin; business rules live in the service layer.
- **Money:** integer paise + `currency` (`INR`). Never floats.
- **Time:** UTC, ISO-8601. **IDs:** UUIDv4.
- **Errors:** `{ code, message, details?, correlationId }`; status codes per `02-architecture.md` §8. `code` is UPPER_SNAKE.
- **Auth:** every endpoint requires a JWT unless listed as public in the constitution. Re-verify JWT via JWKS in each service; enforce role **and ownership** in the service.
- **Validation:** validate all input at the boundary (class-validator / Pydantic / Jakarta Validation).
- **Events:** publish via outbox; consumers idempotent on `eventId`; envelope per `asyncapi.yaml`.
- **Logging:** structured JSON with `correlationId`; never log passwords, tokens, or full PII.
- **Health:** `GET /health` on every service.
- **Config:** env vars only; each service has `.env.example` with dummy values.
- **Tests:** ≥ 70% line coverage; every business rule, state transition and authz check has a unit test. Add/adjust tests with every change.
- **Naming:** REST paths plural kebab-case; JSON camelCase; DB tables snake_case; event routing keys `domain.event_name`.

## Guardrails
- Never read or print `.env` files or real secrets; never hard-code credentials, keys, or tokens.
- No destructive commands (`rm -rf`, `git push --force`, dropping databases) without explicit user approval.
- Don't add dependencies without checking `harness/dependency-policy.md`; pin versions.
- Don't touch another service's database or code to make your service work — use its API or events.
- Commit only when asked. Keep changes scoped to the service/task at hand.

## Build order
auth → gateway → catalog → quote → policy → payment → notification → claims → customer portal → admin portal → rag → agent (ADR-0005).
Done = contract implemented, tests green with ≥ 70% coverage, lint clean, `tasks.md` boxes ticked.
