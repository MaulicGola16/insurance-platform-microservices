# payment-service — Spec

## Purpose
Collect policy premiums and issue refunds through a payment-gateway adapter (a deterministic mock gateway locally), guarantee no double charges, and publish payment outcomes so policy-service can activate policies and notification-service can inform customers.

## Scope
| Feature | FR |
|---|---|
| Pay the premium of a `PENDING_PAYMENT` policy; amount from policy-service | FR-PAY-1 |
| Gateway adapter with mock implementation | FR-PAY-2 |
| Idempotent payment and refund submissions | FR-PAY-3 |
| ADMIN full/partial refunds; automatic pro-rata refund on cancellation | FR-PAY-4, FR-POL-6 |
| Role-scoped payment history and refund listing | FR-PAY-5 |

## Business rules
- **BR-1** The charge amount, currency, owner and agent are read from `GET /internal/policies/{policyId}` at payment time. The client never sends an amount.
- **BR-2** Only the policy owner (CUSTOMER, `policy.customerId = sub`) can pay. The policy must be `PENDING_PAYMENT`, otherwise `POLICY_NOT_PAYABLE`.
- **BR-3** At most one `SUCCEEDED` payment per policy; another attempt → `ALREADY_PAID` (enforced by a partial unique index, not only by a check).
- **BR-4** **Idempotency** (`Idempotency-Key` header, required, UUID). The key is scoped per caller. We store a SHA-256 hash of the canonical request body with the key:
  - new key → process, respond **201**;
  - same key + same body hash → return the stored payment with **200** (even if still `PENDING`), no second charge;
  - same key + different body hash → **409 `IDEMPOTENCY_MISMATCH`**.
  Keys are retained indefinitely (stricter than the contract's 24 h minimum).
- **BR-5** Payment lifecycle: row inserted `PENDING` → gateway `charge` → `SUCCEEDED` (with `gatewayRef`) or `FAILED` (with `failureReason`). A declined charge is still a **201** with `status = FAILED`.
- **BR-6** **Gateway adapter**: all calls go through the `PaymentGateway` interface (`charge`, `refund`). The `mock` implementation is selected by config:
  - `tok_mock_success` → success, `gatewayRef = mock_ch_<uuid>`;
  - `tok_mock_fail` / `tok_mock_declined` → failure `CARD_DECLINED`; `tok_mock_insufficient_funds` →
    `INSUFFICIENT_FUNDS`; `tok_mock_expired_card` → `EXPIRED_CARD`; `tok_mock_incorrect_cvc` → `INCORRECT_CVC`;
  - any other token → failure `INVALID_TOKEN`.
  Mock refunds always succeed (`mock_rf_<uuid>`). Gateway timeout (5 s) → payment `FAILED` with `GATEWAY_TIMEOUT`.
- **BR-7** Outcome events: `SUCCEEDED` → `PaymentSucceeded`; `FAILED` → `PaymentFailed` with `attemptNumber` = number of payments for that policy so far. Written via the outbox in the same transaction as the status update.
- **BR-8** **Refunds**: only on `SUCCEEDED` payments (else `NOT_REFUNDABLE`); `amount ≥ 1` and `amount ≤ payment.amount − Σ(refunds in PENDING or PROCESSED)` (else `REFUND_EXCEEDS_BALANCE`). Balance check and insert happen under a row lock on the payment. ADMIN refunds also require `Idempotency-Key` (BR-4 semantics).
- **BR-9** **Automatic refund**: on `PolicyCancelled` with `refundAmount > 0`, find the policy's `SUCCEEDED` payment and create a refund of `min(refundAmount, remaining balance)`, `initiatedBy = SYSTEM`, reason `Policy cancelled: <reason>`. Deduplicated by `eventId`. No `SUCCEEDED` payment → log WARN, ack.
- **BR-10** A refund that the gateway confirms becomes `PROCESSED` and publishes `RefundProcessed`; gateway failure → `FAILED` (no event). `Payment.refundedAmount` = Σ PROCESSED refunds.
- **BR-11** Visibility: CUSTOMER → own (`customerId = sub`); AGENT → payments whose `agentId = sub`; ADMIN → all.
- **BR-12** No raw card data, CVV or UPI PIN is accepted, stored or logged; only the gateway token, which is not stored in the clear (store the last 4 chars only for support).

## API
Contract: [`specs/contracts/openapi/payment.yaml`](../../contracts/openapi/payment.yaml)

| Method | Path | Roles | Notes |
|---|---|---|---|
| POST | `/payments` | CUSTOMER (owner) | Header `Idempotency-Key`; 201 new, 200 replay |
| GET | `/payments` | CUSTOMER, AGENT, ADMIN | Scoped (BR-11); filters `policyId`, `status` |
| GET | `/payments/{paymentId}` | owner, assigned AGENT, ADMIN | |
| GET | `/payments/{paymentId}/refunds` | owner, assigned AGENT, ADMIN | |
| POST | `/payments/{paymentId}/refunds` | ADMIN | Header `Idempotency-Key` |
| GET | `/health` | public | |

## Events
Contract: [`specs/contracts/events/asyncapi.yaml`](../../contracts/events/asyncapi.yaml)

| Direction | Event | When / effect |
|---|---|---|
| Publish | `PaymentSucceeded` (`payment.succeeded`) | Charge succeeded (BR-7) |
| Publish | `PaymentFailed` (`payment.failed`) | Charge failed (BR-7) |
| Publish | `RefundProcessed` (`payment.refund_processed`) | Refund confirmed (BR-10) |
| Consume | `PolicyCancelled` (`policy.cancelled`) | Automatic refund (BR-9) |
| Consume | `ClaimStatusChanged` | **v2 only** (claim payout) — not subscribed in v1 |

## Error cases
| Condition | HTTP | code |
|---|---|---|
| Missing/invalid `Idempotency-Key`; body validation | 400 | VALIDATION_ERROR |
| Missing/invalid JWT | 401 | UNAUTHENTICATED |
| Not policy owner / not visible / non-ADMIN refund | 403 | FORBIDDEN |
| Policy or payment not found | 404 | POLICY_NOT_FOUND / PAYMENT_NOT_FOUND |
| Policy not `PENDING_PAYMENT` | 409 | POLICY_NOT_PAYABLE |
| Policy already has a SUCCEEDED payment | 409 | ALREADY_PAID |
| Same key, different body | 409 | IDEMPOTENCY_MISMATCH |
| Refund on non-SUCCEEDED payment | 422 | NOT_REFUNDABLE |
| Refund larger than remaining balance | 422 | REFUND_EXCEEDS_BALANCE |
| policy-service / auth-service unreachable | 503 | DEPENDENCY_UNAVAILABLE |

## Acceptance criteria
1. **Given** a `PENDING_PAYMENT` policy with premium 1,076,569, **when** its owner `POST /payments` with `tok_mock_success`, **then** 201, `status = SUCCEEDED`, `amount = 1076569`, and one `PaymentSucceeded` is published.
2. **Given** that request, **when** it is re-sent with the same `Idempotency-Key` and body, **then** 200 with the same payment id and no new charge or event.
3. **Given** the same key with a different `method`, **when** posted, **then** 409 `IDEMPOTENCY_MISMATCH`.
4. **Given** `tok_mock_fail`, **when** paying, **then** 201 with `status = FAILED`, `failureReason = CARD_DECLINED`, and `PaymentFailed` with `attemptNumber = 1`.
5. **Given** a policy that is already paid, **when** a new key is used to pay again, **then** 409 `ALREADY_PAID`.
6. **Given** a SUCCEEDED payment of 1,076,569 with a refund of 1,000,000 processed, **when** ADMIN requests a refund of 100,000, **then** 422 `REFUND_EXCEEDS_BALANCE`.
7. **Given** a `PolicyCancelled` with `refundAmount = 781618` delivered twice, **then** exactly one refund `PROCESSED` for 781,618, one `RefundProcessed`, and `refundedAmount = 781618`.
8. **Given** customer B, **when** paying or reading customer A's policy payments, **then** 403 (pay) / not listed (history).

## Out of scope
Real gateway integration, webhooks/3-D Secure, instalments, multi-currency, claim payouts (v2), chargebacks, reconciliation reports.
