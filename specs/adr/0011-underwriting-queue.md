# ADR-0011: Underwriting queue, claim filing rules, admin users and audit

- Status: Accepted
- Date: 2026-12-03
- Builds on: ADR-0008 (eligibility), ADR-0007 (claims review)

## Decision
1. **Underwriting queue (kyc-service).** When a purchase is refused with `NOT_ELIGIBLE` for income reasons, the
   customer can ask for a human review of that quote (`POST /kyc/me/underwriting`; KYC must be verified first). The
   underwriter (ADMIN) sees a deterministic risk summary — KYC status, verified income, cover-to-income ratio against
   the automatic multiple, quoted vs verified age — and approves or declines with a note. An APPROVED application
   makes **that quote** eligible: policy-service passes `quoteId` to the internal eligibility check, which answers
   `tier = UNDERWRITTEN`. No AI decides underwriting.
2. **Claim filing rules (claims BR-1..BR-3)** are now enforced at filing through policy-service: policy exists (404),
   belongs to the caller (403 `NOT_POLICY_OWNER`), is ACTIVE (422 `POLICY_NOT_ACTIVE`), the incident is in the policy
   period and not in the future (422 `INCIDENT_OUT_OF_PERIOD`), and the amount is within the sum insured (422
   `AMOUNT_EXCEEDS_COVER`). policy-service down → 503 (fail closed).
3. **Admin Users page** on the existing auth-service admin API (list, create AGENT/ADMIN, enable/disable, assign agent).
4. **Audit trail**: claims-service `GET /claims/audit/events` (ADMIN) lists every claim event with its claim number; the
   admin portal merges it with KYC decisions, underwriting decisions and blocked / corrected AI output.
