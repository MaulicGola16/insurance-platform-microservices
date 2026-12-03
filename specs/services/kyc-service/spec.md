# kyc-service — specification

Customer identity verification (KYC) and sum-insured eligibility. Decision record: [ADR-0008](../../adr/0008-kyc-verification-and-cover-eligibility.md);
guardrails: [ADR-0009](../../adr/0009-ai-guardrails.md). Contract: [`kyc.yaml`](../../contracts/openapi/kyc.yaml).

## Functional requirements
- **FR-KYC-1** A CUSTOMER saves full name, date of birth, ID type + number and (optionally) annual income, uploads ID /
  income / address proof, and submits.
- **FR-KYC-2** Submitting runs the verification pipeline in the background: pattern checks, keyword checks, the AI
  read-out (Azure OpenAI vision, strict JSON schema) and guardrails. The result is advisory.
- **FR-KYC-3** An ADMIN reviews the application with the checks and approves, rejects or asks for a resubmission with a
  note. Only ADMIN sees KYC documents and the AI output.
- **FR-KYC-4** Other services ask for status (claims) and eligibility (policy) with a SERVICE token.

## Business rules
- **BR-1** Declared details are validated at the boundary (422): name letters / space / `.'-`; age 18–100; ID format per
  type — PAN `AAA[PCHFATBLJG]A9999A`, Aadhaar 12 digits starting 2–9 with a valid Verhoeff check digit, passport
  `[A-PR-WY]9999999`, driving licence `SS RR YYYY NNNNNNN`, voter ID `AAA9999999`. A PAN whose 5th letter differs from
  the surname initial returns a warning, not an error.
- **BR-2** ID numbers are stored as `HMAC-SHA256(KYC_ID_PEPPER, type:number)` + last 4 characters, never in clear, and
  never sent to the model.
- **BR-3** Editable only in `NOT_STARTED | IN_PROGRESS | RESUBMIT_REQUIRED | REJECTED` (else 409 `KYC_LOCKED`). Submit
  needs details and an `ID_PROOF` document.
- **BR-4** Keyword matching: each document must contain at least N issuer markers for its type (e.g. PAN: "income tax
  department", "permanent account number", "govt. of india"; Form 16 / ITR: "form 16", "gross total income",
  "assessment year"…). "specimen", "sample", "void", "not valid", "dummy"… are a hard failure.
- **BR-5** Pattern matching on document text (PDF text layer + the model's transcription): the declared ID number
  (compared by HMAC), date of birth (several date formats), ≥ 67 % of name tokens, and for income proof the income next
  to an income label within 10 % of the declared value. Model-extracted fields pass the same patterns before use.
- **BR-6** Guardrails: a failed hard check, an unconfirmed ID number, a declared type that does not match what was read,
  or instructions to the AI inside a document cap the recommendation at `NEEDS_MORE_INFO` (logged as `OUTPUT_INVALID`
  `FLAGGED`). Output that fails the schema → check `FAILED` / `INVALID_MODEL_OUTPUT` (logged `BLOCKED`). Every
  document the pipeline reads and every ADMIN view of a profile or document is logged as `RECORD_ACCESS`.
- **BR-7** Customers see the status and the admin's note only (never recommendation, confidence or findings).
- **BR-8** Review only while `AWAITING_REVIEW`; `REJECT` / `REQUEST_RESUBMIT` need a note; `incomeVerified=true` only
  with `APPROVE`, an `INCOME_PROOF` document and a declared income.
- **BR-9** Eligibility (paise, env-configurable): `≤ KYC_FREE_LIMIT_PAISE` (₹1,00,000) → BASIC, always eligible;
  `≤ INCOME_PROOF_LIMIT_PAISE` (₹5,00,000) → VERIFIED KYC, and the quoted age must equal the age from the verified DOB;
  above → also verified income and cover ≤ income × 10 (HEALTH) / 20 (LIFE); MOTOR has no income cap.
- **BR-10** A check stuck `PENDING` for more than 10 minutes reads as `FAILED`; an admin can run it again.

## Acceptance criteria
1. A customer with no KYC can buy ₹1,00,000 of health cover but gets `NOT_ELIGIBLE / KYC_REQUIRED` for ₹3,00,000, and
   `KYC_NOT_VERIFIED` when filing a claim.
2. Saving a PAN `ABCXR1234F` fails with a field error; an Aadhaar with a wrong check digit fails.
3. A matching PAN PDF yields all checks passed and `VERIFY`; a mismatched number, DOB or a SPECIMEN marker yields
   `NEEDS_MORE_INFO` even if the model said `VERIFY`.
4. After ADMIN approval with income verified (₹12,00,000), ₹10,00,000 health cover is eligible; a quote made with the
   wrong age is refused with `AGE_MISMATCH`.
5. Every AI read of a document and every ADMIN view appears in `GET /kyc/guardrail-events`.
