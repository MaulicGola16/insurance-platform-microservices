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
| Typed documents + required-document checklist per product | FR-CLM-6 |
| AI pre-assessment of a claim and its documents (recommendation only) | FR-CLM-7 |
| Human review of the AI verdict: accept (applies it) or override (ADR-0007) | FR-CLM-8 |
| Multi-agent assessment: document, coverage and consistency specialists in parallel, then a decision step (ADR-0013) | FR-CLM-9 |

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
- **BR-11** Documents carry a `docType` (optional on upload, default `OTHER`). Required types per product:
  HEALTH `HOSPITAL_BILL`, `DISCHARGE_SUMMARY`, `ID_PROOF`; MOTOR `REPAIR_ESTIMATE`, `DAMAGE_PHOTO`, `DRIVING_LICENCE`,
  `VEHICLE_RC`; LIFE `DEATH_CERTIFICATE`, `NOMINEE_ID_PROOF`. The claim view lists them with `provided` flags.
- **BR-12** An assessment can be requested by the owner (claim `SUBMITTED`/`UNDER_REVIEW`) or an ADMIN, needs ≥ 1
  document, and only one may be `PENDING` per claim (`ASSESSMENT_IN_PROGRESS`). Requesting it moves a `SUBMITTED` claim
  to `UNDER_REVIEW` (review has started; this is not a decision).
- **BR-13** The AI never changes claim status. Its output is a recommendation `APPROVE | REJECT | NEEDS_MORE_INFO` with
  confidence 0–100, a suggested amount ≤ min(claimed, remaining cover), reasons, rule checks and document findings.
  A failed hard rule (policy not active, incident out of period) turns an `APPROVE` into `NEEDS_MORE_INFO`.
- **BR-14** Only ADMIN reviews, only the latest `COMPLETED` assessment, once (`ASSESSMENT_ALREADY_REVIEWED`), and not when
  documents changed after it (`ASSESSMENT_STALE`). `ACCEPT` applies the verdict through the BR-5/BR-6 rules;
  `OVERRIDE` requires a note and changes nothing else.
- **BR-16** A claim can only be filed by a customer whose KYC is VERIFIED (ADR-0008): claims-service asks kyc-service
  `GET /internal/kyc/{customerId}`; not verified → 409 `KYC_NOT_VERIFIED`; kyc-service down → 503
  `KYC_SERVICE_UNAVAILABLE`.
- **BR-17** AI guardrails (ADR-0009): every record the assessment reads (policy, documents) is logged as
  `RECORD_ACCESS`; instructions found in documents or the description as `UNTRUSTED_CONTENT`; a verdict corrected by
  BR-13 or rejected by schema validation as `OUTPUT_INVALID`. ADMIN reads them at `GET /claims/guardrail-events`.
- **BR-18** Assessment v2 (ADR-0007 §v2): findings carry a stance (`SUPPORTS | CONCERN | MISSING`) and cite source ids
  from the set the model was given (`CLAIM, POLICY, RULES, HISTORY, DOC-n, WORDING-n`); other citations are removed
  and flagged. Confidence is a band `LOW | MEDIUM | HIGH` (lowered to LOW when no finding cites a valid source); red
  flags have a severity. `INSUFFICIENT_EVIDENCE` behaves like `NEEDS_MORE_INFO` on ACCEPT. Earlier claims of the
  customer are given as context only: a `REJECT` whose only concerns cite `HISTORY` becomes `NEEDS_MORE_INFO`.
- **BR-19** Timeline: filing, document uploads, review start, every status change (with its reason) and accepted
  information requests are recorded in the same transaction. Assigned AGENT / ADMIN add notes, customer-visible by
  default or internal. Customers see only customer-visible entries of their own claims.
- **BR-20** Multi-agent assessment (ADR-0013 §6), selected by `ASSESSMENT_ENGINE=multi_agent` (`single` keeps the
  one-call assessor). Graph: `load_context → [documents ∥ coverage ∥ consistency] → decide → validate → persist`.
  - Each specialist returns findings in the BR-18 shape, citing only sources it was given; each finding carries the
    specialist that produced it in `agent` (`DOCUMENTS | COVERAGE | CONSISTENCY | DECISION`).
  - `consistency` may only raise `CONCERN` findings and red flags; it never recommends a verdict, and BR-18's
    history rule still applies.
  - `decide` produces the same assessment schema as today; `validate` applies BR-13, BR-17 and BR-18 unchanged.
  - Any specialist failing or exceeding `ASSESSMENT_NODE_TIMEOUT_SECONDS` → the assessment is `FAILED` (re-runnable,
    BR-12); partial results are never stored as a verdict.
  - API, statuses, customer visibility (BR-15) and the human review (BR-14) do not change.
- **BR-15** Customers see only `assessmentStatus` (`NONE | PENDING | AWAITING_REVIEW | FAILED | REVIEWED`) and the items
  a human requested; never the AI verdict, confidence or reasons.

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
| POST | `/claims/{claimId}/assessments` | owner, ADMIN | BR-12; 202, runs in background |
| GET | `/claims/{claimId}/assessments/latest` | AGENT, ADMIN | full AI output |
| POST | `/claims/{claimId}/assessments/{assessmentId}/review` | ADMIN | BR-14 |
| GET | `/claims/guardrail-events` | ADMIN | BR-17 |
| GET | `/claims/{claimId}/timeline` | owner, assigned AGENT, ADMIN | BR-19 |
| POST | `/claims/{claimId}/notes` | assigned AGENT, ADMIN | BR-19 |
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
| Customer KYC not verified (BR-16) | 409 | `KYC_NOT_VERIFIED` |
| File > 10 MB | 413 | `FILE_TOO_LARGE` |
| File type not pdf/jpeg/png by magic bytes | 415 | `UNSUPPORTED_MEDIA_TYPE` |
| Policy not ACTIVE | 422 | `POLICY_NOT_ACTIVE` |
| Incident date outside policy period / future | 422 | `INCIDENT_OUT_OF_PERIOD` |
| Claimed or approved amount > remaining cover | 422 | `AMOUNT_EXCEEDS_COVER` |
| 6th document / claim closed | 422 | `TOO_MANY_DOCUMENTS` / `CLAIM_CLOSED` |
| Approve without amount/reason, reject without reason | 422 | `DECISION_INCOMPLETE` |
| policy-service unavailable | 503 | `DEPENDENCY_UNAVAILABLE` |
| Assessment requested with no documents | 422 | `NO_DOCUMENTS` |
| Assessment already running | 409 | `ASSESSMENT_IN_PROGRESS` |
| Review of a non-latest / unfinished assessment | 409 | `ASSESSMENT_NOT_REVIEWABLE` |
| Assessment already reviewed / documents changed since | 409 | `ASSESSMENT_ALREADY_REVIEWED` / `ASSESSMENT_STALE` |
| Override without a note | 422 | `DECISION_INCOMPLETE` |

## Acceptance criteria
1. **Given** customer C with an ACTIVE policy (sum insured ₹5,00,000), **when** C files a claim for ₹50,000 with an incident date inside the period, **then** 201, status `SUBMITTED`, a `CLM-2026-xxxxxx` number, and a `claim.filed` event is published.
2. **Given** a policy in `PENDING_PAYMENT`, **when** its owner files a claim, **then** 422 `POLICY_NOT_ACTIVE`.
3. **Given** customer D, **when** D files a claim against C's policy, **then** 403.
4. **Given** a `.pdf`-named file whose bytes are an executable, **when** uploaded, **then** 415 and nothing is stored.
5. **Given** a SUBMITTED claim, **when** ADMIN sets `APPROVED` directly, **then** 409 `INVALID_STATE`.
6. **Given** an UNDER_REVIEW claim on a policy with ₹4,80,000 already approved, **when** ADMIN approves ₹50,000, **then** 422 `AMOUNT_EXCEEDS_COVER`.
7. **Given** an UNDER_REVIEW claim, **when** ADMIN rejects with a reason, **then** status `REJECTED`, `decidedBy/At` set, and `claim.status_changed` published with `fromStatus=UNDER_REVIEW`, `toStatus=REJECTED`.
8. **Given** RabbitMQ is down, **when** a claim is filed, **then** the request still succeeds and the event is published once RabbitMQ recovers (outbox).
9. **Given** a SUBMITTED health claim with a hospital bill and discharge summary, **when** the owner requests an assessment, **then** 202 `PENDING`, the claim becomes `UNDER_REVIEW`, and the completed assessment lists `ID_PROOF` as missing.
10. **Given** a completed `APPROVE` assessment suggesting ₹40,000, **when** ADMIN accepts it, **then** the claim is `APPROVED` for ₹40,000 with the reason, and the assessment records `reviewDecision=ACCEPTED`, `reviewedBy`, `reviewedAt`.
11. **Given** a completed assessment, **when** ADMIN overrides it with a note, **then** the claim status is unchanged and the override is recorded.
12. **Given** a completed assessment, **when** the customer uploads another document and ADMIN tries to accept, **then** 409 `ASSESSMENT_STALE`.
13. **Given** any assessment, **when** the customer reads the claim, **then** the response contains `assessmentStatus` but no recommendation, confidence or reasons.
14. **Given** `ASSESSMENT_ENGINE=multi_agent` and a motor claim missing `VEHICLE_RC`, **when** the assessment completes,
    **then** a `MISSING` finding from `DOCUMENTS` cites the checklist, and the verdict is not `APPROVE`.
15. **Given** a bill dated after the discharge summary's discharge date, **when** the assessment completes, **then**
    `CONSISTENCY` reports a `CONCERN` citing both documents, and the recommendation comes only from `decide`.
16. **Given** the coverage specialist times out, **when** the assessment runs, **then** its status is `FAILED` and no
    recommendation is stored.
17. **Given** the same claim, **when** assessed with `single` and with `multi_agent` (local fallback), **then** both
    responses validate against the same `claims.yaml` assessment schema.

## Out of scope
Automatic payout (v2, via `ClaimStatusChanged` → payment), fraud scoring, surveyor assignment, document virus scanning (noted as a future harness item), claim edits/withdrawal by customer, partial document deletion.
