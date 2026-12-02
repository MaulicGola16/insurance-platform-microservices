# claims-service — Spec

> Optional service (built last among backends). The core buy-a-policy flow must not depend on it.

## Purpose
Let customers file claims against active policies, upload supporting documents and track status; let ADMIN review, approve/reject and mark claims paid. Publishes claim events for notifications.

## Scope
| Feature | FR |
|---|---|
| File a claim against an `ACTIVE` policy | FR-CLM-1 |
| Upload documents (PDF/JPEG/PNG, ≤ 10 MB, ≤ 5 per claim) | FR-CLM-2 |
| Lifecycle `SUBMITTED → UNDER_REVIEW → APPROVED \| REJECTED`, `APPROVED → PAID` | FR-CLM-3 |
| ADMIN decision with reason; approved ≤ remaining sum insured | FR-CLM-4 |
| Track status (customer); view assigned customers' claims (agent) | FR-CLM-5 |

## Business rules
- **BR-1** Only the policy owner (`policy.customerId == sub`) can file a claim; policy must be `ACTIVE` at filing time (`POLICY_NOT_ACTIVE`).
- **BR-2** `incidentDate` must be within `[policy.startDate, policy.endDate]` and not in the future (`INCIDENT_OUT_OF_PERIOD`).
- **BR-3** `claimedAmount` ≤ remaining cover, where remaining = `policy.sumInsured − Σ approvedAmount` of this policy's `APPROVED`/`PAID` claims (`AMOUNT_EXCEEDS_COVER`).
- **BR-4** `claimNumber` = `CLM-<YYYY>-<6-digit sequence>` (DB sequence, zero-padded), assigned at creation.
- **BR-5** Allowed transitions only: `SUBMITTED→UNDER_REVIEW`, `UNDER_REVIEW→APPROVED`, `UNDER_REVIEW→REJECTED`, `APPROVED→PAID`. Anything else → 409 `INVALID_STATE`. Only ADMIN may transition.
- **BR-6** `APPROVED` requires `approvedAmount` (1 ≤ amount ≤ min(claimedAmount, remaining cover at decision time)) and `reason`. `REJECTED` requires `reason`. `decidedBy`, `decidedAt` recorded on both.
- **BR-7** Documents: content type detected from **magic bytes** (not extension or client header) ∈ {pdf, jpeg, png}; size ≤ 10 MB; ≤ 5 per claim; upload allowed only while `SUBMITTED` or `UNDER_REVIEW` (`CLAIM_CLOSED`).
- **BR-8** Stored file names are server-generated UUIDs; original name kept only as metadata (sanitised). Files are never served from a guessable path.
- **BR-9** Visibility: CUSTOMER — own claims; AGENT — claims of customers assigned to them; ADMIN — all.
- **BR-10** Every create and transition writes an outbox event in the same transaction: `ClaimFiled` on create, `ClaimStatusChanged` on each transition.

## API
Contract: [`specs/contracts/openapi/claims.yaml`](../../contracts/openapi/claims.yaml)

| Method | Path | Roles | Notes |
|---|---|---|---|
| POST | `/claims` | CUSTOMER (policy owner) | BR-1..4; validates policy via policy-service |
| GET | `/claims` | CUSTOMER, AGENT, ADMIN | Scoped per BR-9; filters status, policyId; paged |
| GET | `/claims/{claimId}` | owner, assigned AGENT, ADMIN | Includes documents metadata |
| POST | `/claims/{claimId}/documents` | owner | multipart; BR-7/8 |
| GET | `/claims/{claimId}/documents/{documentId}` | owner, assigned AGENT, ADMIN | Streams file |
| PATCH | `/claims/{claimId}/status` | ADMIN | BR-5/6 |
| GET | `/health` | public | |

## Events
- **Published:** `ClaimFiled` (`claim.filed`), `ClaimStatusChanged` (`claim.status_changed`) via outbox.
- **Consumed:** none.

## Error cases
| Condition | HTTP | Code |
|---|---|---|
| Body/field validation fails | 400 | `VALIDATION_ERROR` |
| Missing/invalid JWT | 401 | `UNAUTHENTICATED` |
| Caller not policy owner / not allowed to view / non-ADMIN status change | 403 | `FORBIDDEN` |
| Policy or claim or document not found | 404 | `NOT_FOUND` |
| Invalid status transition | 409 | `INVALID_STATE` |
| File > 10 MB | 413 | `FILE_TOO_LARGE` |
| File type not pdf/jpeg/png by magic bytes | 415 | `UNSUPPORTED_MEDIA_TYPE` |
| Policy not ACTIVE | 422 | `POLICY_NOT_ACTIVE` |
| Incident date outside policy period / future | 422 | `INCIDENT_OUT_OF_PERIOD` |
| Claimed or approved amount > remaining cover | 422 | `AMOUNT_EXCEEDS_COVER` |
| 6th document / claim closed | 422 | `TOO_MANY_DOCUMENTS` / `CLAIM_CLOSED` |
| Approve without amount/reason, reject without reason | 422 | `DECISION_INCOMPLETE` |
| policy-service unavailable | 503 | `DEPENDENCY_UNAVAILABLE` |

## Acceptance criteria
1. **Given** customer C with an ACTIVE policy (sum insured ₹5,00,000), **when** C files a claim for ₹50,000 with an incident date inside the period, **then** 201, status `SUBMITTED`, a `CLM-2026-xxxxxx` number, and a `claim.filed` event is published.
2. **Given** a policy in `PENDING_PAYMENT`, **when** its owner files a claim, **then** 422 `POLICY_NOT_ACTIVE`.
3. **Given** customer D, **when** D files a claim against C's policy, **then** 403.
4. **Given** a `.pdf`-named file whose bytes are an executable, **when** uploaded, **then** 415 and nothing is stored.
5. **Given** a SUBMITTED claim, **when** ADMIN sets `APPROVED` directly, **then** 409 `INVALID_STATE`.
6. **Given** an UNDER_REVIEW claim on a policy with ₹4,80,000 already approved, **when** ADMIN approves ₹50,000, **then** 422 `AMOUNT_EXCEEDS_COVER`.
7. **Given** an UNDER_REVIEW claim, **when** ADMIN rejects with a reason, **then** status `REJECTED`, `decidedBy/At` set, and `claim.status_changed` published with `fromStatus=UNDER_REVIEW`, `toStatus=REJECTED`.
8. **Given** RabbitMQ is down, **when** a claim is filed, **then** the request still succeeds and the event is published once RabbitMQ recovers (outbox).

## Out of scope
Automatic payout (v2, via `ClaimStatusChanged` → payment), fraud scoring, surveyor assignment, document virus scanning (noted as a future harness item), claim edits/withdrawal by customer, partial document deletion.
