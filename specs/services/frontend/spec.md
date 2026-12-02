# frontend — Spec

Two single-page apps that talk **only** to the api-gateway (`/api/**`):
- **customer-portal** (`:5173`): visitors and CUSTOMERs.
- **admin-portal** (`:5174`): ADMINs and AGENTs.

## Purpose
Give customers a self-service journey (browse → quote → compare → buy → pay → manage) and give staff the tools to manage products, premium rules, users, policies, payments, notifications and claims.

## Scope
| Feature | Portal | FR |
|---|---|---|
| Browse products/plans by type, plan detail with coverage | customer | FR-UI-1, FR-CAT-1 |
| Get quote (anonymous OK), breakdown, save, compare 2–3 | customer | FR-UI-1, FR-QUO-1..4 |
| Sign up, log in, refresh, log out, profile | both (signup: customer only) | FR-AUTH-1..3 |
| Buy from quote → pay with mock token → see ACTIVE policy + PDF | customer | FR-UI-1, FR-POL-1..3, FR-PAY-1..3 |
| My policies (renew, cancel), payments, notifications | customer | FR-POL-4..6, FR-PAY-5, FR-NOT-3 |
| File claim, upload documents, track status (feature-flagged) | customer | FR-CLM-1, 2, 5 |
| Products, plans, premium rules (ADMIN) | admin | FR-UI-2, FR-CAT-2..4 |
| Users: create AGENT/ADMIN, enable/disable, assign agent (ADMIN) | admin | FR-AUTH-4 |
| Assigned customers; quote & buy on their behalf (AGENT) | admin | FR-UI-2, FR-QUO-5, FR-POL-1 |
| Sold policies list/filter (ADMIN all, AGENT assigned) | admin | FR-UI-2, FR-POL-4 |
| Payments & refunds (ADMIN refund) | admin | FR-PAY-4, 5 |
| Claim review & decisions (ADMIN), view (AGENT) | admin | FR-UI-2, FR-CLM-4, 5 |
| Notification log, retry, templates (ADMIN) | admin | FR-NOT-3 |

## Business rules
- **BR-1** The UI never computes premiums or amounts; it displays values from quote/policy/payment responses. Money is integer paise formatted as `₹12,345.67` (en-IN grouping).
- **BR-2** All API calls go through one client with base URL `/api`; no service ports are called directly.
- **BR-3** Access token lives **in memory only**; refresh token in `sessionStorage` (tab-scoped, cleared on logout/tab close). On 401 the client performs one single-flight refresh and replays the request; on refresh failure → logout and redirect to login. Tokens are never written to `localStorage`, cookies set by JS, URLs, or logs.
- **BR-4** Route guards: unauthenticated users are redirected to `/login?next=…`. customer-portal account routes require role `CUSTOMER`; admin-portal rejects `CUSTOMER` logins with a message; ADMIN-only routes are hidden from and blocked for AGENT. Guards are UX only — the backend remains the authority.
- **BR-5** Buying requires login. An anonymous quote is carried through login/signup (`next` param) and then purchased with `POST /policies {quoteId}`.
- **BR-6** Checkout offers exactly two mock options: "Test success" → `paymentToken: tok_mock_success`, "Test failure" → `tok_mock_fail`, with method CARD/UPI/NETBANKING. No card-number fields exist anywhere in the UI.
- **BR-7** Each payment attempt generates one `Idempotency-Key` (UUIDv4) reused for retries/double-clicks of that attempt; the Pay button is disabled while the request is in flight.
- **BR-8** After a successful payment the policy page polls `GET /policies/{id}` (every 2 s, max 30 s) until `ACTIVE`, then shows policy number and the document download; otherwise shows "activation pending" with a refresh action.
- **BR-9** Forms validate client-side with the same constraints as the OpenAPI schemas (e.g. password ≥ 10 chars, sum insured ∈ plan options, term ∈ plan options, 2–3 quotes to compare, upload ≤ 10 MB and pdf/jpeg/png). Server `Error.details` are mapped to field errors.
- **BR-10** Every error from the API shows a user-friendly message plus the `correlationId` for support.
- **BR-11** Claims UI is behind `VITE_FEATURE_CLAIMS` (claims-service is optional).
- **BR-12** Accessibility: WCAG 2.1 AA for the customer buy flow (labels, keyboard navigation, focus management on route change, contrast).

## API
Contracts used: [`auth`](../../contracts/openapi/auth.yaml), [`catalog`](../../contracts/openapi/catalog.yaml), [`quote`](../../contracts/openapi/quote.yaml), [`policy`](../../contracts/openapi/policy.yaml), [`payment`](../../contracts/openapi/payment.yaml), [`notification`](../../contracts/openapi/notification.yaml), [`claims`](../../contracts/openapi/claims.yaml). All paths below are prefixed with `/api`.

### customer-portal pages
| Route | Access | API calls |
|---|---|---|
| `/` , `/products?type=` | public | GET `/catalog/products` |
| `/products/:productId` | public | GET `/catalog/products/{productId}` |
| `/plans/:planId/quote` | public | GET `/catalog/plans/{planId}`, POST `/quotes` |
| `/quotes/:quoteId` | public (anonymous) / owner | GET `/quotes/{id}`, POST `/quotes/{id}/save` (login) |
| `/compare?ids=a,b,c` | public | POST `/quotes/compare` |
| `/signup`, `/login` | public | POST `/auth/signup`, `/auth/login` |
| `/checkout/:quoteId` | CUSTOMER | GET `/quotes/{id}`, POST `/policies` |
| `/pay/:policyId` | CUSTOMER | GET `/policies/{id}`, POST `/payments` (+ Idempotency-Key) |
| `/account/policies`, `/account/policies/:id` | CUSTOMER | GET `/policies`, GET `/policies/{id}`, GET `/policies/{id}/document`, POST `/policies/{id}/renew`, POST `/policies/{id}/cancel` |
| `/account/quotes` | CUSTOMER | GET `/quotes`, DELETE `/quotes/{id}` |
| `/account/payments` | CUSTOMER | GET `/payments`, GET `/payments/{id}` |
| `/account/notifications` | CUSTOMER | GET `/notifications` |
| `/account/claims`, `/account/claims/new`, `/account/claims/:id` | CUSTOMER (flag) | GET/POST `/claims`, GET `/claims/{id}`, POST/GET `/claims/{id}/documents…` |
| `/account/profile` | CUSTOMER | GET `/auth/me`, POST `/auth/logout` |

### admin-portal pages
| Route | Access | API calls |
|---|---|---|
| `/login` | public (ADMIN/AGENT only) | POST `/auth/login` |
| `/products`, `/products/new`, `/products/:id` | ADMIN | GET `/catalog/products?includeInactive=true`, POST/PUT `/catalog/products…`, PATCH `/catalog/products/{id}/status` |
| `/products/:id/plans/new`, `/plans/:planId` | ADMIN | POST `/catalog/products/{id}/plans`, GET/PUT `/catalog/plans/{planId}` |
| `/plans/:planId/premium-rule` | ADMIN | PUT `/catalog/plans/{planId}/premium-rule` |
| `/users`, `/users/new`, `/users/:id` | ADMIN | GET/POST `/auth/users`, GET/PATCH `/auth/users/{id}`, PUT `/auth/users/{id}/agent` |
| `/customers`, `/customers/:id` | AGENT | GET `/auth/agents/me/customers`, GET `/auth/users/{id}`, GET `/policies?customerId=`, GET `/quotes?customerId=` |
| `/customers/:id/quote`, `/customers/:id/buy/:quoteId` | AGENT | POST `/quotes` (with `customerId`), POST `/policies` (with `customerId`) |
| `/policies`, `/policies/:id` | ADMIN, AGENT | GET `/policies` (filters), GET `/policies/{id}`, POST `/policies/{id}/cancel` (ADMIN) |
| `/payments`, `/payments/:id` | ADMIN, AGENT (read) | GET `/payments`, GET `/payments/{id}`, GET/POST `/payments/{id}/refunds` (POST ADMIN) |
| `/claims`, `/claims/:id` | ADMIN, AGENT (read) (flag) | GET `/claims`, GET `/claims/{id}`, PATCH `/claims/{id}/status` (ADMIN), document download |
| `/notifications`, `/notifications/templates` | ADMIN | GET `/notifications`, POST `/notifications/{id}/retry`, GET/PUT `/notifications/templates…` |

## Events
None (frontends do not consume RabbitMQ). Asynchronous outcomes are observed by polling (BR-8).

## Error cases
| Condition | HTTP / code | UI behaviour |
|---|---|---|
| Field validation error | 400 `VALIDATION_ERROR` | Inline field errors from `details` (BR-9) |
| Access token expired | 401 | Silent refresh + replay; on failure → login (BR-3) |
| Wrong role / not owner | 403 | "You don't have access" page |
| Not found / quote expired | 404 (`QUOTE_EXPIRED`) | Not-found page; for quotes offer "Re-quote" |
| Quote already used / policy not payable / already paid | 409 `QUOTE_USED` / `POLICY_NOT_PAYABLE` / `ALREADY_PAID` | Explain and link to the existing policy |
| Business rule violation (e.g. `NOT_INSURABLE`, `NOT_RENEWABLE`) | 422 | Message mapped per code |
| Login locked | 423 `ACCOUNT_LOCKED` | "Locked for 15 minutes" message |
| Rate limited | 429 | "Too many attempts, try again shortly" |
| Dependency down | 503 | Retry banner with correlationId (BR-10) |
| Payment declined | 201 with `status: FAILED` | Show `failureReason`, allow new attempt (new Idempotency-Key) |

## Acceptance criteria
1. **Given** a visitor, **when** they browse Health plans, request a quote and compare two quotes, **then** they see each premium breakdown without logging in.
2. **Given** a visitor with a quote, **when** they click Buy, sign up and return, **then** they land on checkout for the same quote and `POST /policies` creates a `PENDING_PAYMENT` policy.
3. **Given** a pending policy, **when** the customer pays with "Test success", **then** within 30 s the policy page shows `ACTIVE`, a policy number and a working PDF download (the core flow in 01-requirements §5).
4. **Given** the customer double-clicks Pay, **then** only one payment is created (same Idempotency-Key, button disabled).
5. **Given** "Test failure", **when** paying, **then** a decline message is shown and the customer can retry with a new attempt.
6. **Given** an AGENT logs into admin-portal, **then** product/user/template management is not visible and direct navigation to `/products/new` shows the access-denied page.
7. **Given** a CUSTOMER tries to log into admin-portal, **then** login is refused with an explanatory message and no token is kept.
8. **Given** an ADMIN edits a premium rule with overlapping age bands, **then** the form shows the 422 `INVALID_BANDS` error and nothing is saved.

## Out of scope
Native mobile apps, SSR/SEO, i18n (English only), dark mode, real payment widgets, offline support, a shared component package between the two portals (v1 duplicates the small API client/UI kit).
