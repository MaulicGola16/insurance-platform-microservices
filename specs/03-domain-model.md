# 03 — Domain Model

Each aggregate belongs to exactly one service. References across services are **by ID only**.
Money: integer paise + `currency` (default `INR`). Timestamps: UTC.

## 1. auth-service (PostgreSQL)
**User**
| Field | Type | Notes |
|---|---|---|
| id | UUID | PK |
| email | string | unique, lower-cased |
| passwordHash | string | bcrypt cost 12 |
| fullName | string | |
| phone | string? | E.164 |
| dateOfBirth | date? | required for CUSTOMER |
| role | enum | `CUSTOMER` \| `AGENT` \| `ADMIN` |
| assignedAgentId | UUID? | CUSTOMER only → User(AGENT) |
| status | enum | `ACTIVE` \| `LOCKED` \| `DISABLED` |
| failedLoginCount, lockedUntil | int, timestamp? | FR-AUTH-5 |
| createdAt, updatedAt | timestamp | |

**RefreshToken** — id, userId, tokenHash, expiresAt, revokedAt?

## 2. catalog-service (MongoDB)
**Product** (collection `products`) — `_id` is a UUIDv4 string (not an ObjectId), exposed as `productId`.
```
{ _id, code: "HEALTH-SECURE", type: "HEALTH"|"MOTOR"|"LIFE", name, description,
  active: bool, plans: [Plan], createdAt, updatedAt }
```
**Plan** (embedded)
```
{ planId: UUID, name, description, active,
  coverage: [{ name, limit (paise), description }],
  exclusions: [string],
  sumInsuredOptions: [paise], termOptionsMonths: [12, 24, 36],
  premiumRule: PremiumRule, addOns: [AddOn] }
```
**PremiumRule**
```
{ baseRatePerLakh: paise,           // annual base premium per ₹1,00,000 sum insured
  riskFactorBasis: "AGE"|"VEHICLE_AGE",
  riskBands: [{ min, max, factor }],          // e.g. age 18–35 → 1.0, 36–45 → 1.3
  sumInsuredBands: [{ minPaise, maxPaise, factor }],
  taxRate: 0.18, version: int, effectiveFrom }
```
**AddOn** — `{ code, name, pricePaise, description }`

## 3. quote-service (Redis + PostgreSQL)
**Quote**
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| customerId | UUID? | null for anonymous quotes |
| createdByAgentId | UUID? | FR-QUO-5 |
| productId, planId | string, UUID | |
| premiumRuleVersion | int | rule used |
| inputs | object | `{ age \| vehicleAgeYears, sumInsured, termMonths, addOns[] }` |
| breakdown | object | `{ basePremium, riskFactor, sumInsuredFactor, addOnsTotal, subtotal, tax, total }` (paise) |
| totalPremium | int (paise) | = breakdown.total |
| status | enum | `ACTIVE` \| `SAVED` \| `USED` \| `EXPIRED` |
| expiresAt | timestamp | 30 min (ACTIVE in Redis) / 30 days (SAVED in PG) |

**Premium formula (annual, then × termMonths/12):**
```
basePremium  = baseRatePerLakh × (sumInsured / 1,00,000)
subtotal     = basePremium × riskFactor × sumInsuredFactor + Σ addOn.pricePaise
tax          = round(subtotal × taxRate)
total        = subtotal + tax                       (rounded half-up to whole paise)
```
Inputs outside every band → 422 `NOT_INSURABLE`.

## 4. policy-service (PostgreSQL)
**Policy**
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| policyNumber | string? | `POL-<TYPE>-<YYYY>-<6 digits>`, set on activation |
| customerId | UUID | owner |
| agentId | UUID? | from JWT `agentId` / creator |
| quoteId | UUID | source quote |
| productType, productId, planId, planName | snapshot | frozen at purchase |
| sumInsured, premiumAmount, currency | paise | locked from quote |
| termMonths, startDate, endDate | | start = activation date |
| status | enum | see state machine |
| previousPolicyId | UUID? | renewal chain |
| paymentDueBy | timestamp? | createdAt + 24 h while PENDING_PAYMENT |
| failedPaymentCount | int | 3 failures → CANCELLED |
| nomineeName, nomineeRelationship | string? | LIFE only |
| documentUrl | string? | PDF on activation |
| createdAt, updatedAt, version | | optimistic locking |

**State machine**
```
PENDING_PAYMENT ──PaymentSucceeded──► ACTIVE ──end+15d──► EXPIRED
       │ 24h unpaid / PaymentFailed×3          │ cancel
       ▼                                        ▼
   CANCELLED                               CANCELLED (pro-rata refund)
```
**Grace period:** between `endDate` and `endDate + 15d` the policy stays `ACTIVE` only so it can be renewed — **cover has ended**. Claims must have `incidentDate` within `[startDate, endDate]`.

**OutboxEvent** — id, aggregateId, type, payload (jsonb), createdAt, publishedAt? (also in payment, claims).
**ProcessedEvent** — eventId (PK), processedAt (consumer dedupe; in every consumer service).

## 5. payment-service (PostgreSQL)
**Payment**
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| policyId, customerId | UUID | from policy-service, not client |
| agentId | UUID? | agent of record, copied from the policy (AGENT scoping) |
| amount, currency | paise | |
| status | enum | `PENDING` \| `SUCCEEDED` \| `FAILED` |
| method | enum | `CARD` \| `UPI` \| `NETBANKING` |
| gatewayRef | string? | provider transaction id |
| failureReason | string? | |
| idempotencyKey | string | unique per customer |
| createdAt, updatedAt | | |

**Refund** — id, paymentId, amount (≤ remaining refundable), reason, status (`PENDING`\|`PROCESSED`\|`FAILED`), initiatedBy (userId or `SYSTEM`), createdAt.

Mock gateway test tokens: `tok_mock_success` → success; `tok_mock_fail` → failure. The frontend sends a gateway token, never a card number (constitution rule 9).

## 6. notification-service (MongoDB)
**Notification** (collection `notifications`)
```
{ _id, userId, channel: "EMAIL"|"SMS", template: "POLICY_ISSUED"|..., to,
  subject?, body, status: "QUEUED"|"SENT"|"FAILED", attempts, lastError?,
  sourceEventId, createdAt, sentAt? }
```
**Template** — `{ code, channel, subject, bodyTemplate (Jinja2) }`

## 7. claims-service (PostgreSQL)
**Claim**
| Field | Type | Notes |
|---|---|---|
| id | UUID | |
| claimNumber | string | `CLM-<YYYY>-<6 digits>` |
| policyId, customerId | UUID | |
| incidentDate | date | within policy period |
| claimedAmount, approvedAmount? | paise | approved ≤ remaining sum insured |
| description | text | |
| status | enum | `SUBMITTED` → `UNDER_REVIEW` → `APPROVED`\|`REJECTED`; `APPROVED` → `PAID` |
| decisionReason, decidedBy, decidedAt | | ADMIN only |
| createdAt, updatedAt | | |

**ClaimDocument** — id, claimId, fileName, contentType (pdf/jpeg/png), sizeBytes (≤ 10 MB), storagePath, uploadedAt.

## 8. Ubiquitous language
| Term | Meaning |
|---|---|
| Product | A line of insurance (e.g. "Health Secure") of one type |
| Plan | A purchasable variant of a product with coverage + premium rule |
| Sum insured | Maximum payable amount over the policy term |
| Premium | Price the customer pays for the term (incl. tax) |
| Quote | A priced, time-limited offer for a plan and risk inputs |
| Policy | A contract created from a quote; active once premium is paid |
| Renewal | A new policy term linked to the previous policy |
| Claim | Customer request for payout under an active policy |
