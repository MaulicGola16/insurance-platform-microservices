# payment-service

Collects premiums and issues refunds via a `PaymentGateway` adapter (deterministic mock locally); guarantees no double charge; publishes payment outcomes.

**Port** 8082 · **DB** PostgreSQL `payment_db` (Flyway) · **Stack** Java 21, Spring Boot 3.3, JPA, Spring AMQP, Resilience4j · Package `com.insurance.payment`

Before coding: read `specs/services/payment-service/{spec,plan,tasks}.md`, `specs/contracts/openapi/payment.yaml`, `asyncapi.yaml`. Conventions: root `CLAUDE.md`. Patterns: `.claude/skills/payment-service/SKILL.md`.

## Commands
```bash
./mvnw spring-boot:run -Dspring-boot.run.profiles=local   # run (needs PG + RabbitMQ)
./mvnw test                                                # unit
./mvnw verify                                              # + Testcontainers ITs + JaCoCo ≥ 70%
```

## Endpoints ([payment.yaml](../../specs/contracts/openapi/payment.yaml))
| Method | Path | Roles |
|---|---|---|
| POST | `/payments` (header `Idempotency-Key`) | CUSTOMER — policy owner only |
| GET | `/payments` | CUSTOMER own · AGENT `agentId = sub` · ADMIN all |
| GET | `/payments/{id}` · `/payments/{id}/refunds` | owner, assigned AGENT, ADMIN |
| POST | `/payments/{id}/refunds` (header `Idempotency-Key`) | ADMIN |
| GET | `/health` | public |

## Events
- **Publishes (outbox):** `payment.succeeded`, `payment.failed` (`attemptNumber`), `payment.refund_processed`
- **Consumes:** `policy.cancelled` → automatic refund (queue `payment-service.policy.cancelled` + `.dlq`). `claim.status_changed` is v2 — do not subscribe.

## Sync dependencies
- policy-service `GET /internal/policies/{id}` (SERVICE token) — source of amount, currency, owner, agent, status
- auth-service `POST /internal/token`, JWKS
- `PaymentGateway.charge/refund` — 5 s timeout, **no retry on charge**

## Rules most likely to be gotten wrong
- **BR-1** Amount comes from policy-service. `PaymentRequest` has **no amount field**; unknown JSON properties fail.
- **BR-3** One SUCCEEDED payment per policy — enforced by partial unique index `(policy_id) WHERE status='SUCCEEDED'`.
- **BR-4** Idempotency per caller: new → 201; same key + same body hash → 200 with stored payment (no charge); same key + different body → 409 `IDEMPOTENCY_MISMATCH`.
- **BR-5** A declined charge is still **201** with `status = FAILED`.
- **BR-6** Mock tokens: `tok_mock_success` → SUCCEEDED; `tok_mock_fail` → `CARD_DECLINED`; anything else → `INVALID_TOKEN`; timeout → `GATEWAY_TIMEOUT`.
- **BR-8** Refund ≤ `amount − Σ(PENDING + PROCESSED refunds)`, checked under a row lock on the payment.
- **BR-9** `PolicyCancelled` refund = `min(refundAmount, balance)`, `initiatedBy = SYSTEM`, dedup by `eventId` (`refunds.source_event_id` UNIQUE).
- **BR-12** Never accept/store/log card numbers, CVV or UPI PIN; store token last 4 only; mask `paymentToken` and `Authorization` in logs.

## Gotchas
- The gateway call happens **outside** any DB transaction: TX1 insert PENDING → charge → TX2 finalize + outbox. A reconciliation job (5 min) completes stuck PENDING rows.
- Concurrent same-key requests: unique `(customer_id, idempotency_key)` violation → re-run the idempotency lookup, don't 500.
- Race on SUCCEEDED partial index → mark the loser FAILED `DUPLICATE_PAYMENT` and refund it.
- Owner check uses the **policy-service response**, never the request body.
- `Payment.refundedAmount` = Σ PROCESSED refunds (computed, not stored separately).
