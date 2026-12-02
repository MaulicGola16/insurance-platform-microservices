# catalog-service — Spec

## Purpose
Owns the insurance product catalog: products (HEALTH, MOTOR, LIFE), their plans, coverage, add-ons and premium rules. Serves the public browse experience and is the source of pricing rules that quote-service reads at quote time. ADMINs manage everything here.

## Scope
| Feature | FR |
|---|---|
| Public list/filter of products by type, product detail with active plans | FR-CAT-1 |
| Plan detail incl. premium rule and add-ons (consumed by quote-service) | FR-CAT-1, FR-QUO-1 |
| ADMIN create/update products, activate/deactivate | FR-CAT-2 |
| ADMIN add/update plans (coverage, options, add-ons, active flag) | FR-CAT-2 |
| ADMIN set premium rules per plan (versioned) | FR-CAT-3 |
| Inactive products/plans hidden from public and unquotable | FR-CAT-4 |

## Business rules
- **BR-1** Product `code` matches `^[A-Z0-9-]{3,40}$` and is unique. `code` and `type` cannot change after creation.
- **BR-2** A plan is publicly visible (and quotable) only if **both** the plan and its product are `active`. Otherwise public reads return 404.
- **BR-3** ADMIN callers see inactive products and plans: `GET /catalog/products?includeInactive=true` and product/plan detail return inactive items for ADMIN. For non-ADMIN callers `includeInactive` is ignored.
- **BR-4** `riskFactorBasis` must match product type: HEALTH and LIFE → `AGE`; MOTOR → `VEHICLE_AGE`.
- **BR-5** Bands (`riskBands`, `sumInsuredBands`): each has `min ≤ max`, `0.1 ≤ factor ≤ 10`; bands of one kind must not overlap. Risk band range must stay within 0–100 (AGE) or 0–30 (VEHICLE_AGE), matching quote input limits.
- **BR-6** Every value in `sumInsuredOptions` (unique, > 0) must fall inside exactly one `sumInsuredBand`. Violations of BR-5/BR-6 → 422 `INVALID_BANDS`.
- **BR-7** `termOptionsMonths` ⊆ {12, 24, 36}, non-empty. Add-on `code` values are unique within a plan.
- **BR-8** Each coverage `limit` ≤ the plan's largest `sumInsuredOption`.
- **BR-9** Premium rule versioning: a new plan starts at `version = 1`. Every change to the premium rule (via `PUT /catalog/plans/{id}/premium-rule` or a changed `premiumRule` in `PUT /catalog/plans/{id}`) increments `version` and sets `effectiveFrom = now`. `taxRate` defaults to 0.18. Quotes record the version they used.
- **BR-10** No hard deletes; products and plans are deactivated instead.
- **BR-11** `startingPremium` on a product summary = the lowest indicative 12-month premium across its visible plans, computed as `baseRatePerLakh × (minSumInsured / 1,00,000) × lowest riskFactor × factor of the band containing minSumInsured`, plus tax, no add-ons, rounded half-up to whole paise. Labelled indicative; quote-service is authoritative.
- **BR-12** All money fields are integer paise (constitution rule 14).
- **BR-13** Concurrent updates to the same product are rejected (optimistic concurrency) with 409 rather than silently overwriting.

## API
Contract: [`specs/contracts/openapi/catalog.yaml`](../../contracts/openapi/catalog.yaml). Public path = `/api` + path below.

| Method | Path | Roles | Notes |
|---|---|---|---|
| GET | `/catalog/products` | public (ADMIN for `includeInactive`) | filter `type`, paginated; BR-3, BR-11 |
| POST | `/catalog/products` | ADMIN | BR-1 |
| GET | `/catalog/products/{productId}` | public | active plans only for non-ADMIN (BR-2, BR-3) |
| PUT | `/catalog/products/{productId}` | ADMIN | `code`/`type` immutable (BR-1) |
| PATCH | `/catalog/products/{productId}/status` | ADMIN | activate/deactivate |
| POST | `/catalog/products/{productId}/plans` | ADMIN | BR-4..BR-9 |
| GET | `/catalog/plans/{planId}` | public | PlanDetail with premiumRule; used by quote-service |
| PUT | `/catalog/plans/{planId}` | ADMIN | BR-4..BR-9 |
| PUT | `/catalog/plans/{planId}/premium-rule` | ADMIN | version++ (BR-9) |
| GET | `/health` | public | |

## Events
None published or consumed (v1). quote-service reads rules synchronously via `GET /catalog/plans/{planId}`.

## Error cases
| Condition | HTTP | code |
|---|---|---|
| Body/query fails validation, bad code pattern, attempt to change `code`/`type`, `riskFactorBasis` mismatch (BR-4), bad term/add-on/coverage (BR-7, BR-8) | 400 | `VALIDATION_ERROR` |
| Missing/invalid token on write | 401 | `UNAUTHENTICATED` |
| Non-ADMIN write | 403 | `FORBIDDEN` |
| Product/plan not found, or inactive for a non-ADMIN caller | 404 | `NOT_FOUND` |
| Product `code` already exists | 409 | `PRODUCT_CODE_TAKEN` |
| Concurrent modification | 409 | `CONCURRENT_MODIFICATION` |
| Overlapping/empty bands, sum-insured option outside bands | 422 | `INVALID_BANDS` |
| MongoDB unavailable | 503 | `SERVICE_UNAVAILABLE` |

## Acceptance criteria
1. **Given** seeded active HEALTH and MOTOR products, **when** a visitor calls `GET /catalog/products?type=HEALTH`, **then** only active HEALTH products are returned, each with `startingPremium`.
2. **Given** an inactive plan, **when** a visitor calls `GET /catalog/plans/{planId}`, **then** 404; **when** an ADMIN calls it, **then** 200.
3. **Given** an ADMIN, **when** they create a product with an existing `code`, **then** 409 `PRODUCT_CODE_TAKEN`.
4. **Given** an ADMIN, **when** they submit a premium rule with age bands 18–35 and 30–45, **then** 422 `INVALID_BANDS`.
5. **Given** a plan with rule version 1, **when** an ADMIN replaces the premium rule, **then** the response has `version = 2` and a new `effectiveFrom`, and `GET /catalog/plans/{id}` returns the new rule.
6. **Given** a MOTOR product, **when** an ADMIN adds a plan with `riskFactorBasis = AGE`, **then** 400 `VALIDATION_ERROR`.
7. **Given** a CUSTOMER token, **when** `POST /catalog/products`, **then** 403.
8. **Given** an active plan whose product is then deactivated, **when** quote-service fetches the plan, **then** 404.

## Out of scope
Product images/media, full-text search, localisation, scheduled (future-dated) premium rules, rule history browsing API, catalog change events.
