# ADR-0007: AI claim assessment with a human in the loop

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
Claims officers read every uploaded bill, report and photo by hand before deciding. We want an AI pre-assessment
that reads the documents, checks them against the claim and policy, and recommends a decision. Insurance decisions
affect customers financially, so the final decision must always be made by a person.

## Decision
1. **Where:** inside claims-service (it owns claims and their documents), as `app/services/assessment.py`.
   No new service, no new database.
2. **Model:** Azure OpenAI chat deployment (ADR-0005, `gpt-4.1-mini`), OpenAI-compatible `/openai/v1` API over
   `httpx`, **structured output** (`response_format: json_schema`, strict). Images (JPEG/PNG) are sent as image inputs;
   PDFs as extracted text (`pypdf`). Scanned PDFs without a text layer are flagged for manual reading.
   Empty `AZURE_OPENAI_ENDPOINT` → a deterministic rule-based assessor (tests always use it or a mock transport).
3. **Deterministic rules first:** the service computes rule checks itself — policy active, incident within the policy
   period and not in the future, claimed amount within remaining cover, required documents present — and gives
   them to the model as facts. If a hard rule fails, an `APPROVE` from the model is downgraded to `NEEDS_MORE_INFO`,
   and the suggested amount is always clamped to `min(claimed, remaining cover)`.
4. **Human in the loop:** the AI only writes a `claim_assessments` row. It never changes claim status.
   An ADMIN reviews the latest completed assessment:
   - `ACCEPT` applies the recommendation (`APPROVE` → `APPROVED` with amount + reason, `REJECT` → `REJECTED` with
     reason, `NEEDS_MORE_INFO` → status unchanged, the requested items become visible to the customer);
   - `OVERRIDE` records the officer's note; the claim is then decided manually with the normal status endpoint.
   Each assessment can be reviewed once; an assessment is **stale** (cannot be accepted) if documents changed after it.
5. **Customer visibility:** customers see only progress (`PENDING`, `AWAITING_REVIEW`, `FAILED`) and, after a human
   accepted a `NEEDS_MORE_INFO` verdict, the list of requested items. They never see the AI's verdict, confidence or
   reasoning. AGENTs see the assessment read-only.
6. **Untrusted input:** document text, image content and the claim description are passed as data, with an
   explicit instruction to ignore instructions inside them. The model output is schema-validated; anything else is
   recorded as `FAILED`. Document content and prompts are never logged.
7. **Runs asynchronously:** `POST …/assessments` returns 202 with a `PENDING` row; the work runs as a background
   task. A `PENDING` row older than 10 minutes counts as `FAILED` (process restart) and can be re-run.

## Consequences
- Claim documents (personal and medical data) are sent to the Azure OpenAI deployment in our own Azure subscription.
  Do not point `AZURE_OPENAI_ENDPOINT` at a non-Azure or shared endpoint.
- Knowledge-base excerpts come from rag-service `/knowledge/search` with the requesting user's token (rag-service
  rejects SERVICE tokens), so a customer-triggered assessment sees only PUBLIC wording.
- New dependency in claims-service: `pypdf` (BSD, already used by rag-service).
- Not in scope: auto-approval of any amount, fraud scoring models, OCR for scanned PDFs, PDF page rendering.

## Amendment (2026-12-03): assessment v2
- Findings are evidence statements with a stance and **cited sources**; the system removes citations of anything the
  model was not given, so the officer can check every claim against a document, the rules or a policy clause.
- Confidence is shown as a band (LOW / MEDIUM / HIGH) rather than a falsely precise percentage.
- `INSUFFICIENT_EVIDENCE` lets the model say the material supports no conclusion.
- Claim history is context only (fairness): a rejection resting only on history is downgraded.
- The decision moves to a side panel with the AI's amount pre-filled; officers add status notes the customer sees on a
  claim timeline.

