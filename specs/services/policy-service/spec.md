# policy-service — Spec

## Purpose
System of record for insurance policies: create a policy from a locked quote, activate it when payment succeeds, issue the policy number and PDF document, handle renewals, cancellations and expiry, and publish policy lifecycle events. The "orders" of the platform.

## Scope
| Feature | FR |
|---|---|
| Buy a policy from a valid quote (CUSTOMER, or AGENT for an assigned customer) | FR-POL-1 |
| Lifecycle `PENDING_PAYMENT → ACTIVE → EXPIRED`, `→ CANCELLED` | FR-POL-2, FR-POL-6 |
| Policy number + PDF document on activation | FR-POL-3 |
| Role/ownership-scoped listing and detail | FR-POL-4 |
| Renewal window and renewal policies | FR-POL-5 |
| Renewal reminders 30/7/1 days before expiry (event) | FR-NOT-2 |
| Cancellation with pro-rata refund (event to payment) | FR-POL-6, FR-PAY-4 |
| Authoritative internal read for payment/claims | FR-PAY-1, FR-CLM-1 |

## Business rules
- **BR-1** Purchase requires a quote that policy-service **consumes** via quote-service (`POST /internal/quotes/{id}/consume`). Premium, sum insured, plan and term are copied from the consumed quote and never change afterwards (snapshot).
- **BR-2** A CUSTOMER buys for themselves; `agentId` = JWT `agentId` claim (may be null). An AGENT must pass `customerId` of a customer assigned to them (verified via auth-service); `agentId` = caller. ADMIN cannot buy.
- **BR-3** LIFE products require `nominee.name` and `nominee.relationship`.
- **BR-4** New policies are `PENDING_PAYMENT` with `paymentDueBy = createdAt + 24 h`; `PolicyPurchased` is published.
- **BR-5** **State machine** (only these transitions are legal; anything else → 409 `INVALID_STATE`):
  ```
  PENDING_PAYMENT ──PaymentSucceeded──────────────► ACTIVE
  PENDING_PAYMENT ──24 h unpaid | 3rd PaymentFailed─► CANCELLED (refund 0)
  PENDING_PAYMENT ──cancel by owner/ADMIN─────────► CANCELLED (refund 0)
  ACTIVE          ──cancel by owner/ADMIN─────────► CANCELLED (pro-rata refund)
  ACTIVE          ──today > endDate + 15 days─────► EXPIRED
  ```
- **BR-6** **Activation** (on `PaymentSucceeded` whose `amount` equals `premiumAmount`): set `startDate` (today UTC; for a renewal, `max(today, previous.endDate + 1 day)`), `endDate = startDate + termMonths − 1 day`, assign `policyNumber`, generate the PDF, set `documentUrl = /policies/{id}/document`, publish `PolicyIssued`.
- **BR-7** **Policy number** `POL-<TYPE>-<YYYY>-<NNNNNN>`: TYPE = productType, YYYY = activation year (UTC), NNNNNN = next value of a global DB sequence, zero-padded to 6 digits. Unique; never reused.
- **BR-8** `PaymentSucceeded` for a policy that is not `PENDING_PAYMENT` (e.g. already CANCELLED) does **not** change state; it is logged at WARN with metric `policy_late_payment_total` for ADMIN to refund manually. Amount mismatch is logged at ERROR and not activated.
- **BR-9** `PaymentFailed` increments `failedPaymentCount`; at 3 the policy is cancelled with reason `PAYMENT_FAILED`.
- **BR-10** **Renewal** allowed while the policy is `ACTIVE` and `endDate − 30 days ≤ today ≤ endDate + 15 days`; the quote's `planId` must equal the policy's (checked **before** consuming via `GET /quotes/{id}`); at most one non-cancelled renewal per policy. Creates a new `PENDING_PAYMENT` policy with `previousPolicyId`.
- **BR-11** **Cancellation** by the owner CUSTOMER (reason `CUSTOMER_REQUEST`) or ADMIN (reason `ADMIN`). `PolicyCancelled.refundAmount`:
  - from `PENDING_PAYMENT`: 0.
  - from `ACTIVE`: `floor(premiumAmount × unusedDays / termDays)` where `termDays = endDate − startDate + 1`, `usedDays = clamp(today − startDate + 1, 0, termDays)`, `unusedDays = termDays − usedDays`. Grace-period cancellations (today > endDate) → 0.
  - Example: premium 1,076,569 paise, 365-day term, cancelled on day 100 → unused 265 → `floor(1,076,569 × 265 / 365)` = **781,618** paise.
- **BR-12** **Schedulers** (UTC): unpaid-timeout sweep every 5 min (BR-4/BR-5); renewal reminders daily 03:30 for ACTIVE policies with `endDate = today + 30 | 7 | 1`, at most once per policy per offset; expiry daily 00:15 (BR-5).
- **BR-13** Visibility: CUSTOMER → `customerId = sub`; AGENT → `agentId = sub`; ADMIN → all. A CUSTOMER requesting another customer's policy by id gets 404 `POLICY_NOT_FOUND` (constitution rule 6); an AGENT outside scope gets 403; lists are always filtered. `/internal/**` requires a SERVICE token.
- **BR-14** Document download only for `ACTIVE` or `EXPIRED` policies; if the PDF is not generated yet → 409 `DOCUMENT_NOT_READY`.
- **BR-15** Every state change and its event are committed in **one DB transaction** via the outbox.
- **BR-16** **Cover eligibility** (ADR-0008): before the quote is consumed, policy-service asks kyc-service
  `GET /internal/kyc/{customerId}/eligibility?productType&sumInsured&age` (SERVICE token). Not eligible → 422
  `NOT_ELIGIBLE` with `details[].field` = `KYC_REQUIRED | AGE_MISMATCH | INCOME_PROOF_REQUIRED |
  EXCEEDS_INCOME_MULTIPLE`; the quote stays usable. kyc-service down → 503 (fail closed). Renewals are checked only
  when the sum insured goes up. Tiers: ≤ ₹1,00,000 none; ≤ ₹5,00,000 verified KYC and quoted age = verified age;
  above that also verified income and cover ≤ income × 10 (HEALTH) / 20 (LIFE).

## API
Contract: [`specs/contracts/openapi/policy.yaml`](../../contracts/openapi/policy.yaml)

| Method | Path | Roles | Notes |
|---|---|---|---|
| POST | `/policies` | CUSTOMER, AGENT | 201 `PENDING_PAYMENT`; AGENT passes `customerId` |
| GET | `/policies` | CUSTOMER, AGENT, ADMIN | Scoped by BR-13; filters status, customerId, productType |
| GET | `/policies/{policyId}` | owner, assigned AGENT, ADMIN | |
| GET | `/policies/{policyId}/document` | owner, assigned AGENT, ADMIN | `application/pdf` |
| POST | `/policies/{policyId}/renew` | owner, assigned AGENT | body `{quoteId}` |
| POST | `/policies/{policyId}/cancel` | owner CUSTOMER, ADMIN | body `{reason}` |
| GET | `/internal/policies/{policyId}` | SERVICE | payment, claims |
| GET | `/health` | public | |

## Events
Contract: [`specs/contracts/events/asyncapi.yaml`](../../contracts/events/asyncapi.yaml)

| Direction | Event | When / effect |
|---|---|---|
| Publish | `PolicyPurchased` (`policy.purchased`) | Policy created (BR-4) |
| Publish | `PolicyIssued` (`policy.issued`) | Activation (BR-6) |
| Publish | `PolicyCancelled` (`policy.cancelled`) | Any cancellation (BR-9, BR-11, timeout) |
| Publish | `PolicyRenewalDue` (`policy.renewal_due`) | Reminder scheduler (BR-12) |
| Consume | `PaymentSucceeded` (`payment.succeeded`) | Activate (BR-6, BR-8) |
| Consume | `PaymentFailed` (`payment.failed`) | Count failures (BR-9) |
| Consume | `RefundProcessed` (`payment.refund_processed`) | Record refund against policy |

## Error cases
| Condition | HTTP | code |
|---|---|---|
| Validation failure; LIFE without nominee | 400 | VALIDATION_ERROR |
| Missing/invalid JWT | 401 | UNAUTHENTICATED |
| Not owner / AGENT not assigned / ADMIN buying / quote belongs to someone else | 403 | FORBIDDEN |
| Policy not found or not visible | 404 | POLICY_NOT_FOUND |
| Quote not found or expired | 404 | QUOTE_EXPIRED |
| Quote already used | 409 | QUOTE_USED |
| Illegal transition (e.g. cancel EXPIRED) | 409 | INVALID_STATE |
| PDF not generated yet | 409 | DOCUMENT_NOT_READY |
| Outside renewal window / renewal already pending | 422 | NOT_RENEWABLE |
| Renewal quote for a different plan | 422 | PLAN_MISMATCH |
| quote-service / auth-service unreachable | 503 | DEPENDENCY_UNAVAILABLE |

## Acceptance criteria
1. **Given** a CUSTOMER with a valid quote, **when** `POST /policies`, **then** 201 with `status = PENDING_PAYMENT`, premium equal to the quote total, `paymentDueBy = createdAt + 24 h`, and one `PolicyPurchased` in the outbox.
2. **Given** the same quote, **when** `POST /policies` again, **then** 409 `QUOTE_USED`.
3. **Given** a `PENDING_PAYMENT` HEALTH policy, **when** `PaymentSucceeded` with the matching amount arrives (twice, same `eventId`), **then** the policy is `ACTIVE` once, has `policyNumber` matching `^POL-HEALTH-\d{4}-\d{6}$`, a PDF is downloadable, and exactly one `PolicyIssued` is published.
4. **Given** a `PENDING_PAYMENT` policy created 25 h ago, **when** the timeout sweep runs, **then** it is `CANCELLED` with a `PolicyCancelled` (`reason = UNPAID_TIMEOUT`, `refundAmount = 0`).
5. **Given** an ACTIVE 365-day policy with premium 1,076,569 on day 100, **when** the owner cancels, **then** `CANCELLED` and `PolicyCancelled.refundAmount = 781618`.
6. **Given** an ACTIVE policy whose `endDate` is 7 days away, **when** the reminder job runs twice the same day, **then** exactly one `PolicyRenewalDue` with `daysUntilExpiry = 7`.
7. **Given** an ACTIVE policy with `endDate` 60 days away, **when** `POST /renew`, **then** 422 `NOT_RENEWABLE`.
8. **Given** customer B's token, **when** `GET /policies/{A's policy}`, **then** 404 `POLICY_NOT_FOUND` (constitution rule 6); and `GET /policies` for B never lists A's policies.

## Out of scope
Endorsements (mid-term changes), partial payments/instalments, real e-signature on documents, grace-period coverage rules, claim-based sum-insured tracking (claims-service owns that), automatic refund of late payments (BR-8 manual).
