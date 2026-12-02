# 01 — Requirements

## 1. Actors
| Actor | Description |
|---|---|
| Visitor | Unauthenticated user browsing the public catalog |
| CUSTOMER | Registered user who gets quotes, buys policies, pays premiums, files claims |
| AGENT | Sales/service agent; works on behalf of assigned customers |
| ADMIN | Operations staff; manages products, plans, premium rules, users, claims |
| System | Scheduled jobs (renewal reminders, policy expiry) |

## 2. Functional requirements

### Authentication & users (auth-service)
- **FR-AUTH-1** Visitor aged 18+ can sign up with email, password, name, phone, date of birth → role CUSTOMER.
- **FR-AUTH-2** User can log in and receive an access token (15 min) and refresh token (7 days).
- **FR-AUTH-3** User can refresh tokens and log out (refresh token revoked).
- **FR-AUTH-4** ADMIN can create AGENT and ADMIN accounts and assign customers to an agent.
- **FR-AUTH-5** Account is locked for 15 minutes after 5 consecutive failed logins. ADMIN can unlock early by setting status `ACTIVE`.
- **FR-AUTH-6** On first start, if no ADMIN exists, one is created from `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD` env vars.

### Catalog (catalog-service)
- **FR-CAT-1** Anyone can list products by type (HEALTH, MOTOR, LIFE) and view plans with coverage details.
- **FR-CAT-2** ADMIN can create, update, activate/deactivate products and plans.
- **FR-CAT-3** ADMIN can set premium rules per plan (base rate, age bands, sum-insured bands, add-on prices).
- **FR-CAT-4** Inactive plans are hidden from the public catalog and cannot be quoted.

### Quotes (quote-service)
- **FR-QUO-1** Visitor or CUSTOMER can request a premium quote for a plan given risk inputs (age or vehicle age, sum insured, term, add-ons).
- **FR-QUO-2** Quote response shows a premium breakdown (base, factors, add-ons, tax, total).
- **FR-QUO-3** Customer can compare up to 3 quotes side by side.
- **FR-QUO-4** CUSTOMER can save a quote; saved quotes are valid for 30 days. Unsaved quotes expire after 30 minutes.
- **FR-QUO-5** AGENT can create quotes on behalf of an assigned customer.

### Policies (policy-service)
- **FR-POL-1** CUSTOMER (or their AGENT) can buy a policy from a valid, unexpired quote. Premium is locked from the quote.
- **FR-POL-2** New policy starts in `PENDING_PAYMENT`; becomes `ACTIVE` when payment succeeds; `CANCELLED` if unpaid after 24 h.
- **FR-POL-3** On activation a policy number (`POL-<TYPE>-<YYYY>-<6 digits>`) and a PDF policy document are issued.
- **FR-POL-4** CUSTOMER sees only own policies; AGENT sees assigned customers' policies; ADMIN sees all.
- **FR-POL-5** Policies can be renewed from 30 days before expiry until 15 days after (grace); renewal creates a new term in `PENDING_PAYMENT`.
- **FR-POL-6** Policies past end date + grace are marked `EXPIRED`. CUSTOMER/ADMIN can cancel an active policy (pro-rata refund).

### Payments (payment-service)
- **FR-PAY-1** CUSTOMER can pay the premium of a `PENDING_PAYMENT` policy. Amount is taken from the policy, never from the client.
- **FR-PAY-2** Payments go through a gateway adapter; locally a mock gateway that succeeds/fails deterministically by test card.
- **FR-PAY-3** Duplicate submissions with the same `Idempotency-Key` return the original result.
- **FR-PAY-4** ADMIN can issue a full or partial refund; cancellation triggers an automatic pro-rata refund.
- **FR-PAY-5** Users can view payment history for their own policies.

### Notifications (notification-service)
- **FR-NOT-1** Send email (and SMS where phone exists) on: policy purchased (payment pending), policy issued, policy cancelled, payment succeeded, payment failed, refund processed, claim filed, claim status changed.
- **FR-NOT-2** Send renewal reminders 30, 7, and 1 days before expiry.
- **FR-NOT-3** Store a log of every notification with delivery status; users can list their own notifications.
- **FR-NOT-4** Locally, email goes to MailHog and SMS is logged to console.

### Claims (claims-service, optional)
- **FR-CLM-1** CUSTOMER can file a claim against an `ACTIVE` policy with amount, incident date, description.
- **FR-CLM-2** CUSTOMER can upload supporting documents (PDF/JPG/PNG, ≤ 10 MB each, ≤ 5 per claim).
- **FR-CLM-3** Claim lifecycle: `SUBMITTED → UNDER_REVIEW → APPROVED | REJECTED → PAID` (approved only).
- **FR-CLM-4** ADMIN approves/rejects with a reason; approved amount ≤ remaining sum insured.
- **FR-CLM-5** Customer can track claim status; AGENT can view assigned customers' claims.

### Frontend
- **FR-UI-1** Customer portal: browse → quote → compare → buy → pay → my policies / payments / claims.
- **FR-UI-2** Admin/Agent portal: product & plan management, premium rules, sold policies, customer list (agent), claim review.

## 3. Non-functional requirements
| ID | Requirement |
|---|---|
| NFR-1 Performance | p95 < 300 ms for reads, < 800 ms for quote calculation and purchase, at 50 req/s locally |
| NFR-2 Availability | A failure in notification or claims must not block buy/pay flow (async decoupling) |
| NFR-3 Security | OWASP Top 10 mitigated; JWT RS256; bcrypt (cost ≥ 12) passwords; rate limit 100 req/min/IP at gateway, 10 req/min on login |
| NFR-4 Observability | Structured JSON logs with correlationId; `/health` on all services |
| NFR-5 Quality | ≥ 70% coverage; no Critical/High scanner findings |
| NFR-6 Portability | Whole platform runs with `docker compose up` on a dev laptop (≤ 8 GB RAM) |
| NFR-7 Data | All money in integer paise; all timestamps UTC |

## 4. Out of scope (v1)
Real payment gateway, real email/SMS providers, KYC verification, underwriting workflows, multi-currency, i18n, Kubernetes production deploy (manifests only).

## 5. Acceptance — core flow
A new visitor signs up, browses Health plans, gets a quote, buys the policy, pays with the mock success card, sees the policy as `ACTIVE` with a policy number and downloadable document, and receives a "policy issued" email in MailHog — all via the gateway.
