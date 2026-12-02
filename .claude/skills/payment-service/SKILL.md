---
name: payment-service
description: Scaffold and extend the payment-service (Java 21 / Spring Boot 3.3, PostgreSQL + Flyway, RabbitMQ outbox, mock payment gateway adapter). Use when creating, modifying or testing code under services/payment-service/ — premium payments, Idempotency-Key handling, refunds, the PolicyCancelled auto-refund consumer, gateway adapters and reconciliation.
---

# payment-service skill

Read first: `services/payment-service/CLAUDE.md`, `specs/services/payment-service/{spec,plan,tasks}.md`, `specs/contracts/openapi/payment.yaml`. Security config, error handler, outbox relay and consumer dedupe are **identical to policy-service** — copy them from `.claude/skills/policy-service/SKILL.md` (package `com.insurance.payment`).

## Scaffold
```bash
cd services/payment-service
curl -s https://start.spring.io/starter.zip \
  -d type=maven-project -d language=java -d javaVersion=21 -d bootVersion=3.3.5 \
  -d groupId=com.insurance -d artifactId=payment-service -d packageName=com.insurance.payment \
  -d dependencies=web,validation,data-jpa,postgresql,flyway,oauth2-resource-server,amqp,actuator \
  -o /tmp/payment.zip && unzip -n /tmp/payment.zip -d .
```
Add (pinned): `resilience4j-spring-boot3` 2.2.0, `logstash-logback-encoder` 7.4, `spring-retry`; test: Testcontainers 1.20.x (postgresql, rabbitmq), WireMock 3, Awaitility; JaCoCo 0.8.12 ≥ 0.70 on `verify`.
In `application.yml`: `spring.jackson.deserialization.fail-on-unknown-properties: true` (BR-1 — a client-sent `amount` must fail).

## Layout
| Package | Contents |
|---|---|
| `controller/` | `PaymentController`, `RefundController`, `GlobalExceptionHandler` |
| `service/` | `PaymentService`, `RefundService`, `IdempotencyService`, `PaymentQueryService` (BR-11 scope), `gateway/` (`PaymentGateway`, `MockPaymentGateway`), `client/` (`PolicyClient`, `ServiceTokenProvider`) |
| `repository/` · `entity/` · `dto/` · `config/` · `event/` | as in policy-service; `event/PolicyEventsListener` consumes `policy.cancelled` |
| `resources/db/migration/V1__init.sql` | payments, refunds, outbox_event, processed_event + the unique/partial indexes from plan.md |

## Core patterns

**Gateway adapter (BR-6)** — business code depends only on the interface:
```java
public interface PaymentGateway {
  ChargeResult charge(ChargeRequest req);   // amount, currency, method, token, paymentId
  RefundResult refund(RefundRequest req);
}
@Component @ConditionalOnProperty(name = "payment.gateway", havingValue = "mock")
class MockPaymentGateway implements PaymentGateway {
  public ChargeResult charge(ChargeRequest r) {
    return switch (r.token()) {
      case "tok_mock_success" -> ChargeResult.ok("mock_ch_" + UUID.randomUUID());
      case "tok_mock_fail"    -> ChargeResult.failed("CARD_DECLINED");
      default                 -> ChargeResult.failed("INVALID_TOKEN");
    };
  }
  public RefundResult refund(RefundRequest r) { return RefundResult.ok("mock_rf_" + UUID.randomUUID()); }
}
```

**Idempotency (BR-4)**:
```java
public Optional<Payment> replayOrThrow(UUID customerId, UUID key, String requestHash) {
  return payments.findByCustomerIdAndIdempotencyKey(customerId, key).map(existing -> {
    if (!existing.getRequestHash().equals(requestHash)) throw new ApiException(CONFLICT, "IDEMPOTENCY_MISMATCH");
    return existing;                                   // controller returns 200
  });
}
static String hash(PaymentRequest body) {              // canonical: sorted keys, no whitespace
  return DigestUtils.sha256Hex(CANONICAL_MAPPER.writeValueAsString(body));
}
```

**Pay flow (charge outside any TX)**:
```java
public PaymentResult pay(Jwt caller, UUID key, PaymentRequest req) {
  UUID sub = UUID.fromString(caller.getSubject());
  String h = IdempotencyService.hash(req);
  var replay = idempotency.replayOrThrow(sub, key, h);
  if (replay.isPresent()) return PaymentResult.replayed(replay.get());
  PolicyDto policy = policyClient.get(req.policyId());                    // amount source (BR-1)
  if (!policy.customerId().equals(sub)) throw new ApiException(FORBIDDEN, "FORBIDDEN");
  if (policy.status() != PENDING_PAYMENT) throw new ApiException(CONFLICT, "POLICY_NOT_PAYABLE");
  Payment p = tx.insertPending(policy, sub, key, h, req);                  // TX1; unique-violation → re-run replayOrThrow
  ChargeResult r = gateway.charge(ChargeRequest.of(p, req.paymentToken())); // no TX, 5 s timeout, no retry
  return PaymentResult.created(tx.finalizeWithOutbox(p.getId(), r));        // TX2: status + PaymentSucceeded/Failed
}
```

**Refund balance under lock (BR-8)**:
```java
@Transactional
public Refund createRefund(UUID paymentId, long amount, String reason, String initiatedBy) {
  Payment p = payments.findByIdForUpdate(paymentId).orElseThrow(() -> new ApiException(NOT_FOUND, "PAYMENT_NOT_FOUND"));
  if (p.getStatus() != SUCCEEDED) throw new ApiException(UNPROCESSABLE_ENTITY, "NOT_REFUNDABLE");
  long balance = p.getAmount() - refunds.sumPendingOrProcessed(paymentId);
  if (amount < 1 || amount > balance) throw new ApiException(UNPROCESSABLE_ENTITY, "REFUND_EXCEEDS_BALANCE");
  return refunds.save(Refund.pending(p, amount, reason, initiatedBy));
}
```

**Auto-refund consumer (BR-9)**: in one TX insert `processed_event` (duplicate → return), skip `refundAmount == 0`, find SUCCEEDED payment (none → WARN + return), `createRefund(min(refundAmount, balance), "Policy cancelled: " + reason, "SYSTEM")` with `source_event_id = eventId`; after commit call `gateway.refund`, then TX: PROCESSED + outbox `RefundProcessed` (or FAILED, no event).

**Log masking (BR-12)**: Logback `MaskingJsonGeneratorDecorator` for `paymentToken` and `Authorization`; persist only `token_last4`.

## Recipe: add an endpoint
1. Contract first: `payment.yaml` (+ spec API table).
2. DTO `record` with validation (`@Pattern("^tok_[A-Za-z0-9_]{1,64}$")` for tokens; never an amount field).
3. Service method: scope through `PaymentQueryService`; money changes under row lock; events via outbox.
4. Controller: `@RequestHeader("Idempotency-Key") UUID key` on money-moving endpoints; `@PreAuthorize`.
5. Tests: rule unit test + IT incl. replay/mismatch and authz matrix.
6. Tick `specs/services/payment-service/tasks.md`.

## Recipe: add a test
```java
@Test void should_charge_once_for_concurrent_same_key_requests() throws Exception {
  wiremock.stubFor(get("/internal/policies/" + POLICY).willReturn(okJson(policyJson(POLICY, CUSTOMER, 1_076_569L, "PENDING_PAYMENT"))));
  UUID key = UUID.randomUUID();
  var pool = Executors.newFixedThreadPool(10);
  var results = pool.invokeAll(Collections.nCopies(10, () ->
      mvc.perform(post("/payments").with(customerJwt(CUSTOMER)).header("Idempotency-Key", key)
          .contentType(APPLICATION_JSON).content(payBody(POLICY, "tok_mock_success")))
         .andReturn().getResponse().getStatus()));
  assertThat(results).extracting(Future::get).containsOnly(201, 200).containsOnlyOnce(201);
  assertThat(payments.countByPolicyId(POLICY)).isEqualTo(1);
  assertThat(outbox.countByEventType("PaymentSucceeded")).isEqualTo(1);
}
```

## Before finishing
- [ ] No amount accepted from clients; owner check uses policy-service data
- [ ] Idempotency: new 201 / replay 200 / mismatch 409 covered by tests, incl. concurrency
- [ ] Gateway called outside DB transactions; stuck PENDING handled by reconciliation
- [ ] Refund balance checked under `FOR UPDATE`; auto-refund dedupes on `eventId`
- [ ] Tokens/Authorization masked in logs; no card data anywhere
- [ ] `./mvnw verify` green, JaCoCo ≥ 70%; `tasks.md` ticked
