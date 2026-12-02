# payment-service — Plan

## Stack & libraries
| Concern | Choice |
|---|---|
| Runtime | Java 21, Spring Boot 3.3.x, Maven wrapper |
| Web / validation | spring-boot-starter-web, spring-boot-starter-validation |
| Persistence | Spring Data JPA, PostgreSQL driver 42.7, Flyway 10 |
| Security | spring-boot-starter-oauth2-resource-server (JWKS, RS256) |
| Messaging | spring-boot-starter-amqp |
| HTTP clients | Spring `RestClient` + Resilience4j 2.2 |
| Logging | logstash-logback-encoder 7.4 |
| Tests | JUnit 5, AssertJ, Mockito, Spring Boot Test, Testcontainers 1.20 (PostgreSQL, RabbitMQ), WireMock 3, Awaitility; JaCoCo 0.8.12 |

## Folder layout
```
services/payment-service/
├── CLAUDE.md
├── pom.xml
├── Dockerfile
├── src/main/java/com/insurance/payment/
│   ├── PaymentServiceApplication.java
│   ├── controller/   PaymentController, RefundController, HealthController, GlobalExceptionHandler
│   ├── service/      PaymentService, RefundService, IdempotencyService (hashing, replay/mismatch),
│   │                 PaymentQueryService (scoping), gateway/ (PaymentGateway interface, MockPaymentGateway,
│   │                 ChargeRequest/Result, RefundRequest/Result), client/ (PolicyClient, ServiceTokenProvider)
│   ├── repository/   PaymentRepository, RefundRepository, OutboxEventRepository, ProcessedEventRepository
│   ├── entity/       Payment, PaymentStatus, PaymentMethod, Refund, RefundStatus, OutboxEvent, ProcessedEvent
│   ├── dto/          PaymentRequest, PaymentResponse, RefundRequest, RefundResponse, PageResponse, ErrorResponse, PolicyDto
│   ├── config/       SecurityConfig, RabbitConfig, RestClientConfig, ResilienceConfig, GatewayConfig, CorrelationIdFilter
│   └── event/        EventEnvelope, OutboxPublisher, PolicyEventsListener, payload records
├── src/main/resources/
│   ├── application.yml (+ application-local.yml)
│   └── db/migration/V1__init.sql
└── src/test/java/com/insurance/payment/...
```

## Data design (PostgreSQL `payment_db`, Flyway)
**`payments`**
| Column | Type | Constraint |
|---|---|---|
| id | uuid | PK |
| policy_id | uuid | NOT NULL |
| customer_id | uuid | NOT NULL |
| agent_id | uuid | NULL (snapshot from policy, for AGENT scoping) |
| amount | bigint | NOT NULL, > 0 |
| currency | char(3) | DEFAULT 'INR' |
| method | varchar(12) | CHECK in (CARD, UPI, NETBANKING) |
| token_last4 | varchar(4) | NULL |
| status | varchar(10) | CHECK in (PENDING, SUCCEEDED, FAILED) |
| gateway_ref | varchar(64) | NULL |
| failure_reason | varchar(64) | NULL |
| idempotency_key | uuid | NOT NULL |
| request_hash | char(64) | NOT NULL (SHA-256 hex) |
| created_at, updated_at | timestamptz | NOT NULL |
| version | bigint | `@Version` |

Constraints / indexes: UNIQUE `(customer_id, idempotency_key)`; partial UNIQUE `(policy_id) WHERE status = 'SUCCEEDED'` (BR-3); index `(policy_id)`, `(customer_id, created_at DESC)`, `(agent_id, created_at DESC)`.

**`refunds`**
| Column | Type | Constraint |
|---|---|---|
| id | uuid | PK |
| payment_id | uuid | FK → payments(id) |
| amount | bigint | NOT NULL, > 0 |
| reason | varchar(500) | NOT NULL |
| status | varchar(10) | CHECK in (PENDING, PROCESSED, FAILED) |
| initiated_by | varchar(40) | user id or `SYSTEM` |
| idempotency_key | uuid | NULL for SYSTEM |
| request_hash | char(64) | NULL for SYSTEM |
| source_event_id | uuid | UNIQUE, NULL for ADMIN refunds |
| gateway_ref | varchar(64) | NULL |
| created_at, updated_at | timestamptz | |

UNIQUE `(initiated_by, idempotency_key)`; index `(payment_id)`.
**`outbox_event`**, **`processed_event`**: same shape as policy-service.

## Key flows
**Pay (`POST /payments`)**
1. Validate header + DTO; `requestHash = sha256(canonicalJson(body))`.
2. `IdempotencyService.lookup(sub, key)`: found & same hash → 200 with stored payment; found & different → 409 `IDEMPOTENCY_MISMATCH`.
3. `PolicyClient.get(policyId)` (service token) → 404 / owner check (403) / status check `POLICY_NOT_PAYABLE`.
4. TX1: insert `PENDING` payment (amount from policy, agent_id snapshot). Unique violation on `(customer_id, key)` → re-run step 2 (concurrent duplicate); on partial index → `ALREADY_PAID`. Pre-check for an existing SUCCEEDED payment returns `ALREADY_PAID` early.
5. Outside any transaction: `gateway.charge(amount, currency, method, token)` (timeout 5 s).
6. TX2: update status / gatewayRef / failureReason; outbox `PaymentSucceeded` or `PaymentFailed` (`attemptNumber = count(payments where policy_id)`). Partial-index violation on SUCCEEDED (race) → mark FAILED `DUPLICATE_PAYMENT` and auto-refund via gateway (log ERROR).
7. Return 201.
Crash between 5 and 6 leaves `PENDING`: a reconciliation job (every 5 min) queries the gateway by payment id (mock: re-derive from token outcome) and completes TX2.

**ADMIN refund** — idempotency check (scope `initiated_by = sub`) → TX: `SELECT payment FOR UPDATE` → BR-8 checks → insert `PENDING` refund → commit → `gateway.refund` → TX: set `PROCESSED`/`FAILED` + outbox `RefundProcessed` if processed.

**PolicyCancelled consumer** — TX: insert `processed_event` (duplicate → ack) → skip if `refundAmount = 0` → find SUCCEEDED payment for policy (none → WARN) → lock, compute `min(refundAmount, balance)` → insert refund (`SYSTEM`, `source_event_id = eventId`) → commit → gateway refund → TX: finalize + outbox `RefundProcessed`.

**Outbox relay** — identical to policy-service (`SKIP LOCKED`, publisher confirms, 1 s delay, 7-day purge).

## Security implementation
- Resource server with JWKS, `iss`/`aud` validation, `role` → authorities; `/health` public; `POST /payments/*/refunds` → `hasRole('ADMIN')`; others authenticated.
- Owner check against the **policy-service response**, not the request body (BR-1, BR-2).
- `PaymentQueryService` applies the BR-11 scope to every read.
- `paymentToken` is `@Pattern(^tok_[A-Za-z0-9_]{1,64}$)`; only last 4 chars persisted; a Logback mask for `paymentToken` and `Authorization`.
- No amount field accepted on `PaymentRequest` (unknown properties fail: `spring.jackson.deserialization.fail-on-unknown-properties=true`).
- Service token via `ServiceTokenProvider` (client credentials), secret from env.

## Integrations
| Target | Call | Timeout | Retry | Circuit breaker |
|---|---|---|---|---|
| policy-service | `GET /internal/policies/{id}` | 2 s | 2 × backoff 200 ms | `policy`: 50% / 20 calls → open 30 s |
| auth-service | `POST /internal/token` | 2 s | 2 × backoff | `auth` |
| Payment gateway | `PaymentGateway.charge/refund` | 5 s | **no retry** on charge; refund retried by reconciliation job | `gateway` breaker → 503 when open |

Messaging: exchange `insurance.events`; queue `payment-service.policy.cancelled` bound to `policy.cancelled`, DLX → `payment-service.policy.cancelled.dlq`; manual ack, 3 attempts (1 s, 5 s, 25 s) then DLQ.

## Configuration
| Variable | Example (dummy) | Purpose |
|---|---|---|
| SERVER_PORT | 8082 | HTTP port |
| DB_URL | jdbc:postgresql://localhost:5432/payment_db | PG |
| DB_USERNAME / DB_PASSWORD | payment_user / changeme | |
| RABBITMQ_HOST / RABBITMQ_PORT | localhost / 5672 | Broker |
| RABBITMQ_USERNAME / RABBITMQ_PASSWORD | guest / guest | Local only |
| AUTH_JWKS_URL | http://localhost:3001/.well-known/jwks.json | JWT verification |
| JWT_ISSUER / JWT_AUDIENCE | insurance-auth / insurance-platform | |
| AUTH_SERVICE_URL | http://localhost:3001 | Service token |
| POLICY_SERVICE_URL | http://localhost:8081 | Policy lookup |
| SERVICE_CLIENT_ID / SERVICE_CLIENT_SECRET | payment-service / dummy-local-secret | Client credentials |
| PAYMENT_GATEWAY | mock | Adapter selection |
| GATEWAY_TIMEOUT_MS | 5000 | BR-6 |

## Testing strategy
- **Unit**: `IdempotencyService` (new / replay / mismatch; canonical JSON ordering), `MockPaymentGateway` token outcomes, refund balance math (exact balance, 1 paisa over), scope predicates, `attemptNumber`.
- **Integration** (Testcontainers PostgreSQL + RabbitMQ, WireMock policy/auth): AC-1..AC-8; **concurrent** same-key submissions (10 threads) → one charge; concurrent different-key payments for one policy → one SUCCEEDED; duplicate `PolicyCancelled` → one refund; reconciliation completes a stuck `PENDING`.
- **Contract**: responses vs `payment.yaml`; published payloads vs `asyncapi.yaml`; WireMock stubs generated from the `Policy` schema in `policy.yaml`.
- **Gate**: JaCoCo ≥ 0.70 line coverage in `mvn verify`; `IdempotencyService` and `RefundService` near 100%.

## Observability
- JSON logs: `service=payment-service`, `correlationId`, `userId`, `paymentId`, `policyId`, `eventId`; tokens masked, amounts allowed.
- `GET /health` → `{status, checks: {db, rabbit, gateway}}`.
- Micrometer: `payments_total{status,method}`, `payment_amount_paise_sum`, `refunds_total{status,initiator}`, `idempotent_replays_total`, `outbox_pending`, `payments_pending_stuck` gauge.
