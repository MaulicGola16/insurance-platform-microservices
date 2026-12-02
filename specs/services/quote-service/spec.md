# quote-service — Spec

## Purpose
Price insurance plans from catalog premium rules and the customer's risk inputs, let users compare and save quotes, and hand a locked, single-use quote to policy-service at purchase time. The "cart" of the platform.

## Scope
| Feature | FR |
|---|---|
| Calculate a premium quote with breakdown (anonymous or logged in) | FR-QUO-1, FR-QUO-2 |
| Compare 2–3 quotes | FR-QUO-3 |
| Save a quote for 30 days; unsaved quotes expire after 30 min | FR-QUO-4 |
| AGENT quotes on behalf of an assigned customer | FR-QUO-5 |
| Lock + consume a quote for purchase (internal, policy-service only) | FR-POL-1 |
| Reject quotes for inactive plans | FR-CAT-4 |

## Business rules
- **BR-1** Pricing uses the plan's **current** premium rule fetched from catalog-service; the rule `version` is stored on the quote (`premiumRuleVersion`).
- **BR-2** Formula (from `03-domain-model.md`), computed with exact decimals:
  ```
  basePremium    = round(baseRatePerLakh × sumInsured / 1,00,00,000 paise)   // per ₹1,00,000
  annualSubtotal = basePremium × riskFactor × sumInsuredFactor + Σ addOn.pricePaise
  subtotal       = round(annualSubtotal × termMonths / 12)
  tax            = round(subtotal × taxRate)
  total          = subtotal + tax
  ```
  `round` = half-up to whole paise. Never use binary floats (Python `Decimal`).
- **BR-3** `riskFactor` comes from `riskBands` using `age` when `riskFactorBasis = AGE`, `vehicleAgeYears` when `VEHICLE_AGE`; the matching input is required. `sumInsuredFactor` comes from `sumInsuredBands`. No matching band → `NOT_INSURABLE`.
- **BR-4** `sumInsured` must be one of the plan's `sumInsuredOptions`; `termMonths` one of `termOptionsMonths`; every add-on code must exist on the plan.
- **BR-5** Inactive or unknown plan/product → `PLAN_NOT_AVAILABLE`.
- **BR-6** New quotes are `ACTIVE`, stored in **Redis** with TTL 30 min (`expiresAt = createdAt + 30 min`). Expired Redis quotes simply disappear (404).
- **BR-7** `POST /quotes/{id}/save` moves the quote to **PostgreSQL** as `SAVED`, `expiresAt = now + 30 days`, binds an anonymous quote to the caller, and deletes the Redis copy. Saving an already-saved own quote is a no-op returning it.
- **BR-8** Ownership: anonymous quotes (`customerId = null`) are readable by anyone holding the id until expiry. Owned quotes are readable by the owner, their assigned AGENT (`createdByAgentId` or JWT check), and ADMIN.
- **BR-9** AGENT may create a quote with `customerId` only for a customer assigned to them (verified via auth-service). The quote stores `customerId` and `createdByAgentId`.
- **BR-10** **Consume is atomic and single-use:** in one atomic operation the quote must exist, be unexpired, be `ACTIVE` or `SAVED`, and belong to the buyer or be anonymous; it is then marked `USED` and bound to the buyer. A second consume returns `QUOTE_USED`. A consumed quote is never released (if policy creation later fails, the customer re-quotes).
- **BR-11** Compare accepts 2–3 distinct quote ids, each readable by the caller under BR-8; returns `cheapestQuoteId` (lowest `totalPremium`, tie → earliest `createdAt`) and `highestSumInsuredQuoteId`.
- **BR-12** Only `SAVED` quotes can be deleted, by their owner.

### Worked example (Health plan, 12 months)
Inputs: `sumInsured = 5,00,00,000` paise (₹5,00,000), `age = 40`, `termMonths = 12`, add-on `ROOM_RENT_WAIVER`.
Rule: `baseRatePerLakh = 1,23,457` paise, age band 36–45 → `1.3`, SI band ₹3L–₹10L → `0.95`, add-on `1,50,000` paise, `taxRate 0.18`.

| Step | Calculation | Paise |
|---|---|---|
| basePremium | 123457 × 50,000,000 / 10,000,000 = 617,285 | 617,285 |
| × risk × SI | 617,285 × 1.3 × 0.95 = 762,346.975 | 762,346.975 |
| + add-ons | 762,346.975 + 150,000 = 912,346.975 | |
| subtotal | × 12/12, round half-up | **912,347** |
| tax | 912,347 × 0.18 = 164,222.46 → round | **164,222** |
| total | 912,347 + 164,222 | **1,076,569** (₹10,765.69) |

The same inputs with `termMonths = 24` → subtotal `round(912,346.975 × 2) = 1,824,694`, tax `328,445` (328,444.92), total `2,153,139`.

## API
Contract: [`specs/contracts/openapi/quote.yaml`](../../contracts/openapi/quote.yaml)

| Method | Path | Roles | Notes |
|---|---|---|---|
| POST | `/quotes` | public, CUSTOMER, AGENT, ADMIN | 201 Quote; `customerId` body field AGENT only |
| GET | `/quotes` | CUSTOMER, AGENT, ADMIN | Saved quotes; AGENT/ADMIN may filter `customerId` |
| GET | `/quotes/{quoteId}` | public (anonymous quotes), owner, AGENT, ADMIN | 404 if expired |
| DELETE | `/quotes/{quoteId}` | owner | SAVED only |
| POST | `/quotes/{quoteId}/save` | CUSTOMER, AGENT (for assigned) | Redis → PG |
| POST | `/quotes/compare` | public, any role | 2–3 ids |
| POST | `/internal/quotes/{quoteId}/consume` | SERVICE (policy-service) | Not routed by gateway |
| GET | `/health` | public | |

## Events
None published or consumed in v1.

## Error cases
| Condition | HTTP | code |
|---|---|---|
| Body/query fails validation; missing `age`/`vehicleAgeYears` for basis | 400 | VALIDATION_ERROR |
| Missing/invalid JWT where required | 401 | UNAUTHENTICATED |
| Not owner / AGENT not assigned / non-SERVICE on internal route | 403 | FORBIDDEN |
| Plan or product unknown or inactive | 404 | PLAN_NOT_AVAILABLE |
| Quote not found or expired | 404 | QUOTE_NOT_FOUND (consume: QUOTE_EXPIRED) |
| Already consumed | 409 | QUOTE_USED |
| Input outside every risk/SI band | 422 | NOT_INSURABLE |
| `sumInsured` not in options | 422 | INVALID_SUM_INSURED |
| `termMonths` not in options | 422 | INVALID_TERM |
| Unknown add-on code | 422 | UNKNOWN_ADDON |
| catalog-service or auth-service unreachable / circuit open | 503 | DEPENDENCY_UNAVAILABLE |

## Acceptance criteria
1. **Given** the plan and inputs of the worked example, **when** `POST /quotes`, **then** 201 with `breakdown.subtotal = 912347`, `tax = 164222`, `total = 1076569`, `status = ACTIVE`, `expiresAt ≈ now + 30 min`.
2. **Given** an ACTIVE quote older than 30 minutes, **when** `GET /quotes/{id}`, **then** 404.
3. **Given** a logged-in CUSTOMER and an anonymous quote, **when** `POST /quotes/{id}/save`, **then** status `SAVED`, `customerId` = caller, `expiresAt ≈ now + 30 days`, and it appears in `GET /quotes`.
4. **Given** age 70 and a plan whose bands stop at 65, **when** `POST /quotes`, **then** 422 `NOT_INSURABLE`.
5. **Given** a valid quote, **when** policy-service calls consume twice concurrently, **then** exactly one gets 200 and the other 409 `QUOTE_USED`.
6. **Given** a quote saved by customer A, **when** consume is called with `customerId = B`, **then** 403 and the quote stays `SAVED`.
7. **Given** an AGENT and a customer not assigned to them, **when** `POST /quotes` with that `customerId`, **then** 403.
8. **Given** three quotes, **when** `POST /quotes/compare`, **then** 200 with the correct `cheapestQuoteId` and `highestSumInsuredQuoteId`.

## Out of scope
Discount codes, multi-member family floater pricing, underwriting/medical loadings, real-time rule change notifications (cache TTL is enough), quote PDFs.
