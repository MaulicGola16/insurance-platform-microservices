# payment-service — Tasks

## Setup
- [ ] T-01 Generate Spring Boot 3.3 / Java 21 Maven project with dependencies from plan; package `com.insurance.payment`.
- [ ] T-02 `application.yml` bound to env vars; `.env.example` with dummy values; `fail-on-unknown-properties=true`.
- [ ] T-03 `CorrelationIdFilter`, JSON logging with masking for `paymentToken` / `Authorization`, `GlobalExceptionHandler`.

## Data
- [ ] T-04 Flyway `V1__init.sql`: `payments`, `refunds`, `outbox_event`, `processed_event` with all unique / partial-unique indexes.
- [ ] T-05 JPA entities + repositories; `@Version` on `Payment`; balance query `sum(amount) where status in (PENDING, PROCESSED)`.

## Core logic
- [ ] T-06 `PaymentGateway` interface + `MockPaymentGateway` (token outcomes, timeout simulation flag) selected by `PAYMENT_GATEWAY` (BR-6, FR-PAY-2).
- [ ] T-07 `IdempotencyService`: canonical JSON + SHA-256, replay (200) vs mismatch (409) (BR-4, FR-PAY-3).
- [ ] T-08 `PolicyClient` + `ServiceTokenProvider` with Resilience4j (BR-1).
- [ ] T-09 `PaymentService.pay()`: owner + status checks, PENDING insert, charge outside TX, finalize + outbox (BR-1..BR-3, BR-5, BR-7, FR-PAY-1).
- [ ] T-10 Race handling: unique-key collision → replay; SUCCEEDED partial-index collision → `ALREADY_PAID` / duplicate auto-refund.
- [ ] T-11 Reconciliation job for stuck `PENDING` payments and refunds.
- [ ] T-12 `RefundService.adminRefund()` with row lock + balance rule (BR-8, FR-PAY-4).
- [ ] T-13 `RefundService.autoRefund(PolicyCancelled)` (BR-9).
- [ ] T-14 `refundedAmount` computation (BR-10).

## API
- [ ] T-15 `PaymentController`: `POST /payments` (201 / 200), `GET /payments`, `GET /payments/{id}`.
- [ ] T-16 `RefundController`: `GET` + `POST /payments/{id}/refunds`.
- [ ] T-17 Pagination and filters per contract (FR-PAY-5).

## Security
- [ ] T-18 `SecurityConfig`: JWKS, `iss`/`aud`, roles; ADMIN-only refund creation.
- [ ] T-19 `PaymentQueryService` scoping for CUSTOMER / AGENT / ADMIN (BR-11).
- [ ] T-20 Token pattern validation, last-4 storage only, confirm no token in logs (BR-12).

## Events
- [ ] T-21 Envelope + payload records for `PaymentSucceeded`, `PaymentFailed`, `RefundProcessed` matching `asyncapi.yaml`.
- [ ] T-22 `OutboxPublisher` relay (SKIP LOCKED, confirms, purge).
- [ ] T-23 `RabbitConfig` + `PolicyEventsListener` on `payment-service.policy.cancelled` with DLQ and `processed_event` dedupe.

## Tests
- [ ] T-24 Unit: idempotency, mock gateway, refund math, scope predicates.
- [ ] T-25 Integration: AC-1..AC-5 (pay, replay, mismatch, decline, already paid).
- [ ] T-26 Integration: AC-6 refund balance; AC-7 duplicate `PolicyCancelled` → single refund.
- [ ] T-27 Integration: AC-8 cross-customer; concurrent same-key and different-key submissions.
- [ ] T-28 Contract: responses vs `payment.yaml`; payloads vs `asyncapi.yaml`.
- [ ] T-29 JaCoCo ≥ 70% in `mvn verify`.

## Docker & health
- [ ] T-30 Multi-stage `Dockerfile` (temurin 21 JRE, non-root).
- [ ] T-31 `GET /health` with db, rabbit, gateway checks.
- [ ] T-32 Verify in docker-compose and via gateway `/api/payments`; full buy → pay → ACTIVE flow.

## Docs
- [ ] T-33 Fill `services/payment-service/CLAUDE.md` (port, DB, endpoints, events, mock tokens, test command).
- [ ] T-34 Fill `.claude/skills/payment-service/SKILL.md`.

## Definition of Done
- [ ] All `payment.yaml` endpoints and payment events implemented; consumer for `policy.cancelled` live.
- [ ] Every acceptance criterion automated and green; no double charge under concurrency tests.
- [ ] Line coverage ≥ 70%; no Critical/High SonarQube, Semgrep, OWASP Dependency-Check, Trivy or Gitleaks findings.
- [ ] No card/token data in DB (except last 4) or logs, verified by test.
