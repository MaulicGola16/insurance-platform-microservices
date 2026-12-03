# 02 — Architecture

## 1. Context
```
          ┌──────────────────────┐    ┌──────────────────────┐
          │  Customer Portal     │    │  Admin/Agent Portal  │
          │  :5173               │    │  :5174               │
          └──────────┬───────────┘    └──────────┬───────────┘
                     └────────────┬──────────────┘
                          ┌───────▼────────┐
                          │  API Gateway   │  :8080  JWT check, routing, rate limit
                          └───────┬────────┘
   ┌──────────┬──────────┬────────┼──────────┬───────────┬──────────┐
   ▼          ▼          ▼        ▼          ▼           ▼          ▼
 Auth     Catalog     Quote    Policy     Payment     Claims    Notification
 :3001     :3002      :8001     :8081      :8082       :8003       :8002
 (PG)      (PG)    (Redis+PG)   (PG)        (PG)        (PG)        (PG)
                                  │          │           │          ▲
                                  └──────────┴───────────┴──────────┘
                                     RabbitMQ topic exchange `insurance.events`

   AI layer (ADR-0005) — also behind the gateway:
   /api/assistant ─► Agent :8005 (PG agent_db) ── caller's JWT ──► RAG, Catalog, Policy, Claims, Payment (read-only)
   /api/kyc ──────► KYC :8006 (PG kyc_db, Blob kyc-documents, Azure OpenAI) ◄── SERVICE token ── Policy, Claims
   /api/knowledge ─► RAG   :8004 (PG rag_db + pgvector)
                     both ──► Azure OpenAI (Foundry) /openai/v1 — or local fallback when not configured
```

## 2. Services, ports, stores
| Service | Port | Stack | Datastore | DB / schema name |
|---|---|---|---|---|
| customer-portal | 5173 | React + TS (Vite) | – | – |
| admin-portal | 5174 | React + TS (Vite) | – | – |
| api-gateway | 8080 | Python / FastAPI (httpx proxy) | – (Redis DB 1 for rate-limit counters) | – |
| auth-service | 3001 | Python / FastAPI | PostgreSQL | `auth_db` |
| catalog-service | 3002 | Python / FastAPI | PostgreSQL | `catalog_db` |
| quote-service | 8001 | Python / FastAPI | Redis + PostgreSQL | `quote_db` |
| notification-service | 8002 | Python / FastAPI + worker | PostgreSQL | `notification_db` |
| claims-service | 8003 | Python / FastAPI | PostgreSQL | `claims_db` |
| policy-service | 8081 | Python / FastAPI | PostgreSQL | `policy_db` |
| payment-service | 8082 | Python / FastAPI | PostgreSQL | `payment_db` |
| rag-service | 8004 | Python / FastAPI + Azure OpenAI | PostgreSQL + pgvector | `rag_db` |
| agent-service | 8005 | Python / FastAPI + Azure OpenAI (tool calling) | PostgreSQL | `agent_db` |
| kyc-service | 8006 | Python / FastAPI + Azure OpenAI (vision) | PostgreSQL + Blob | `kyc_db` |

Infra (docker-compose): PostgreSQL 16 + pgvector (`infra/postgres/Dockerfile`, container `:5432`, host `:55432`; one server, one database + user per service), no MongoDB (ADR-0004), Redis 7 `:6379`, RabbitMQ 3 `:5672` / UI `:15672`, MailHog SMTP `:1025` / UI `:8025`.

## 3. Gateway routing
| Public path prefix | Upstream | Auth |
|---|---|---|
| `/api/auth/**` | auth-service | public: signup, login, refresh; rest JWT |
| `/api/catalog/**` | catalog-service | GET public; writes ADMIN |
| `/api/quotes/**` | quote-service | optional auth (anonymous allowed, JWT forwarded if present): `POST /api/quotes`, `GET /api/quotes/{id}`, `POST /api/quotes/compare`; rest JWT |
| `/api/policies/**` | policy-service | JWT |
| `/api/payments/**` | payment-service | JWT |
| `/api/claims/**` | claims-service | JWT |
| `/api/notifications/**` | notification-service | JWT |
| `/api/knowledge/**` | rag-service | JWT (document writes ADMIN, enforced in the service); 90 s timeout |
| `/api/assistant/**` | agent-service | JWT; `POST /api/assistant/chat` limited to 20/min/user; 90 s timeout |
| `/api/kyc/**` | kyc-service | JWT; customers `/kyc/me/**`, ADMIN `/kyc/applications/**` (ADR-0008) |

The gateway strips `/api` before forwarding. It never routes `/internal/**`.

## 4. Authentication flow
1. auth-service signs JWTs with **RS256**; public key exposed at `GET /.well-known/jwks.json`.
2. Gateway caches JWKS, validates signature, `exp`, `iss=insurance-auth`, `aud=insurance-platform`.
3. Gateway forwards the original `Authorization` header plus `X-User-Id`, `X-User-Role`, `X-Correlation-Id`.
4. Downstream services **re-verify the JWT** (defense in depth, same JWKS) and enforce role + ownership themselves.
5. Claims: `sub` (user id), `role`, `agentId` (for customers with an assigned agent), `email`.

Service-to-service calls (`/internal/**`) use a short-lived service token (client-credentials JWT with `role=SERVICE`) issued by auth-service.

## 5. Synchronous calls (REST)
| Caller → Callee | Call | Why |
|---|---|---|
| quote → catalog | `GET /catalog/plans/{id}` (incl. premium rules) | Price a quote from current rules |
| policy → quote | `POST /internal/quotes/{id}/consume` | Atomically lock premium & inputs and mark quote USED |
| payment → policy | `GET /internal/policies/{id}` | Get authoritative amount & owner |
| claims → policy | `GET /internal/policies/{id}` | Validate policy is ACTIVE & owner |
| notification → auth | `GET /internal/users/{id}` | Recipient email/phone for a user id |
| quote, policy → auth | `GET /auth/users/{id}` (caller's AGENT token) | Verify a customer is assigned to the calling agent; auth enforces the rule |
| policy → quote | `GET /quotes/{id}` (caller's token) | Renewal: check the new quote is for the same plan before consuming it |
| agent → rag | `POST /knowledge/search` (caller's token) | Ground answers in policy documents |
| agent → catalog, policy, claims, payment | `GET` list/detail endpoints (caller's token) | Answer account questions; the owning service's RBAC/ownership applies unchanged. The agent never writes to them — sensitive requests become local `AgentTask`s for a human |
| rag, agent → Azure OpenAI | `POST /openai/v1/embeddings`, `/openai/v1/chat/completions` (`api-key`) | Embeddings and generation (ADR-0005); 30 s timeout, 2 retries on 429/5xx |

Timeouts 2 s, 2 retries with backoff on idempotent GETs, circuit breaker on policy/payment (Resilience4j) and quote (tenacity).

## 6. Asynchronous events (RabbitMQ)
Exchange `insurance.events` (topic, durable). Routing key = event type in dot form. Each consumer owns a durable queue + dead-letter queue (`<service>.<event>.dlq`). Full schemas: `contracts/events/asyncapi.yaml`.

| Event | Routing key | Producer | Consumers |
|---|---|---|---|
| PolicyPurchased | `policy.purchased` | policy | notification |
| PolicyIssued | `policy.issued` | policy | notification |
| PolicyCancelled | `policy.cancelled` | policy | payment (pro-rata refund), notification |
| PolicyRenewalDue | `policy.renewal_due` | policy (scheduler) | notification |
| PaymentSucceeded | `payment.succeeded` | payment | policy (activate), notification |
| PaymentFailed | `payment.failed` | payment | policy, notification |
| RefundProcessed | `payment.refund_processed` | payment | policy, notification |
| ClaimFiled | `claim.filed` | claims | notification |
| ClaimStatusChanged | `claim.status_changed` | claims | notification, payment (on APPROVED → payout, v2) |

Publishing uses the **transactional outbox** pattern in policy, payment, and claims (event row written in the same DB transaction, relayed to RabbitMQ). Delivery is at-least-once; consumers dedupe on `eventId`.

## 7. Buy-a-policy sequence
```
Customer   Gateway   Quote   Catalog   Policy   Payment   RabbitMQ   Notification
   │ POST /api/quotes ──►│──GET plan──►│
   │◄── quote (premium) ─│
   │ POST /api/policies {quoteId} ───────────►│──POST /internal/quotes/{id}/consume──► Quote
   │◄── 201 PENDING_PAYMENT ──────────────────│── PolicyPurchased ──►│──────────►│ email
   │ POST /api/payments {policyId} + Idempotency-Key ─────►│──GET /internal/policies/{id}──► Policy
   │◄── 201 SUCCEEDED ─────────────────────────────────────│── PaymentSucceeded ─►│
   │                                         Policy ◄─────────────────────────────│ activate → ACTIVE
   │                                                    PolicyIssued ──►│─────────►│ email + doc link
   │ GET /api/policies/{id} → ACTIVE, policyNumber
```

## 8. Cross-cutting
- **Correlation:** gateway generates `X-Correlation-Id` if absent; all services log it and copy it into event headers.
- **Errors:** every service returns the `Error` shape `{code, message, details?, correlationId}` (see OpenAPI). Generic codes used everywhere: `VALIDATION_ERROR`, `UNAUTHENTICATED`, `FORBIDDEN`, `NOT_FOUND` (a service may use a specific `<RESOURCE>_NOT_FOUND`, e.g. `POLICY_NOT_FOUND`, where its spec names one), `INVALID_STATE`, `RATE_LIMITED`, `PAYLOAD_TOO_LARGE`, `SERVICE_UNAVAILABLE` (the service's own datastore is down), `DEPENDENCY_UNAVAILABLE` (a downstream service/broker is down), `GATEWAY_TIMEOUT` (gateway only), `INTERNAL_ERROR`. Domain-specific codes are listed in each contract and `spec.md`. HTTP: 400 validation, 401 unauthenticated, 403 forbidden, 404 not found, 409 state conflict, 422 business rule, 429 rate limit, 503 dependency down.
- **Health:** `GET /health` → `{status: "UP"|"DOWN", checks: {...}}`.
- **Config:** 12-factor; env vars only. See each service's `.env.example`.
- **Documents:** each service has its own volume — policy PDFs in `policy-docs` (`/data/policy-documents`), claim uploads in `claims-docs` (`/data/claim-documents`). No shared volume (ADR-0002). With `AZURE_STORAGE_ACCOUNT_NAME` set, documents (incl. rag-service originals) go to Azure Blob Storage, one private container per service; the volumes become the offline fallback (ADR-0006).
- **User contact data:** notification-service resolves email/phone via auth-service `GET /internal/users/{userId}` (SERVICE token), cached briefly; events carry only ids.
- **Agent of record:** `agentId` is copied onto quotes/policies/payments/claims when they are created. Reassigning a customer to another agent affects new business only; existing records keep their agent of record. ADMIN can see everything.

## AI guardrails (ADR-0009)
Every AI flow (assistant, knowledge Q&A, claim assessment, KYC check) uses the same `ai_guardrails.py`:
prompt validation before the model, `scan_untrusted` on documents / chunks / tool results, and output validation
after it (schema, PII, system-prompt leakage, unverified ids and amounts). Each service logs `guardrail_event` rows
(metadata only) and exposes them to ADMIN at `GET /<prefix>/guardrail-events`; the admin portal merges the four feeds.
`scripts/check-shared-modules.py` fails when the copies drift.
