# ADR-0008: KYC verification and sum-insured eligibility

- Status: Accepted
- Date: 2026-12-03
- Supersedes: "KYC verification" in `01-requirements.md` §4 and `auth-service/spec.md` out-of-scope lists

## Context
Customers file claims and buy cover of any size with self-declared data. We need to know who the person is before money
leaves (claims) and whether they are eligible for the cover they buy (a ₹5,00,000 policy needs more assurance than a
₹1,00,000 one). The decision must stay with a person (same principle as ADR-0007).

## Decision
1. New **kyc-service** (Python 3.14 / FastAPI, port 8006, PostgreSQL `kyc_db`, documents in the `kyc-documents`
   container through the same object-store module as ADR-0006). It owns the KYC profile, KYC documents, verification
   checks and the eligibility rules. Public prefix `/api/kyc`.
2. **Verification = deterministic checks + AI + human.** On submit the service runs, in order:
   - *Pattern matching* on declared data at the boundary (422 on failure): name, date of birth (age 18–100), and the
     ID number format for its type — PAN (`AAAPA1234A`, 4th char holder type), Aadhaar (12 digits, Verhoeff checksum),
     passport, driving licence, voter ID.
   - *Keyword matching* on each document's text (PDF text layer, or the model's transcription of an image): the issuer
     markers expected for the declared type (e.g. "Income Tax Department" + "Permanent Account Number" for PAN) must be
     present; words such as SPECIMEN / SAMPLE / VOID are red flags.
   - *Pattern matching* on document text: the declared ID number, date of birth, name tokens and (for income proof) the
     annual income must be found in the document.
   - *AI check* (Azure OpenAI vision, strict JSON schema): reads the documents, extracts name / DOB / ID number /
     income, and recommends VERIFY, REJECT or NEEDS_MORE_INFO. The system recomputes every match itself from the
     extracted fields; the model's own claims of "match" are not trusted. A failed hard check (ID number, name or DOB
     mismatch, specimen marker, ID format) caps the recommendation at NEEDS_MORE_INFO.
   - An **admin** then approves (→ VERIFIED), rejects, or asks the customer to resubmit with a note. The customer never
     sees the AI recommendation, only the status and the admin's note.
3. **ID numbers are not stored in clear.** We keep an HMAC-SHA256 (`KYC_ID_PEPPER`) and the last 4 characters.
4. **Eligibility for a sum insured** (kyc-service is the single source of truth; thresholds are env-configurable):

   | Sum insured | Requirement |
   |---|---|
   | ≤ ₹1,00,000 | none |
   | ₹1,00,000 – ₹5,00,000 | KYC VERIFIED; quoted age must equal the age from the verified date of birth |
   | > ₹5,00,000 | as above **and** verified income; cover ≤ income × multiple (HEALTH 10×, LIFE 20×; MOTOR has no income cap) |

   policy-service asks `GET /internal/kyc/{customerId}/eligibility` (SERVICE token) before consuming the quote and
   refuses the purchase with `422 NOT_ELIGIBLE` and reasons. The customer portal shows the same answer before purchase
   via `GET /kyc/me/eligibility`.
5. **Claims gate:** claims-service refuses to file a claim (`409 KYC_NOT_VERIFIED`) unless the customer's KYC is
   VERIFIED (`GET /internal/kyc/{customerId}`).

## Consequences
- Existing customers must complete KYC before filing a new claim or buying cover above ₹1,00,000.
- One more service, database and container; policy-service and claims-service gain a synchronous dependency
  (fail closed: 503 when kyc-service is down).
- Keyword and pattern rules are heuristics that help the reviewer; they do not prove authenticity.
