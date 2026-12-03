# ADR-0009: AI guardrails — prompt validation, record access audit, LLM response validation

- Status: Accepted
- Date: 2026-12-03
- Extends: ADR-0005 §6, ADR-0007

## Context
Four services now send user or document text to a model: agent-service (assistant), rag-service (knowledge Q&A),
claims-service (claim assessment) and kyc-service (identity check). Each had its own partial checks. We need the same
input rules everywhere, a record of which records the AI touched for whom, validation of what the model returns, and one
place for admins to see it.

## Decision
1. **One guardrail module, copied verbatim** into each AI service as `app/services/ai_guardrails.py` (no shared package:
   each service builds from its own folder). `scripts/check-shared-modules.py` fails CI when the copies drift.
2. **Prompt validation** (`validate_prompt`) before anything reaches a model: Unicode NFKC normalisation, removal of
   zero-width/control characters, empty and length limits, prompt-injection and jailbreak patterns, encoded payloads
   (base64 blobs are decoded and re-scanned), runaway repetition, and PII masking (Aadhaar, PAN, card, phone, email).
   Untrusted content (documents, knowledge chunks, tool results) goes through `scan_untrusted` and is fenced as data.
3. **Record access** — every record an AI flow reads is checked by the owning service with the caller's own token
   (agent tools) or by the service's ownership rules (claims, KYC), and written as a `RECORD_ACCESS` event
   (`ALLOWED`/`DENIED`) with actor, role, resource type and id. Never the record contents.
4. **LLM response validation** (`check_output`):
   - structured outputs are parsed against a strict schema; failure → `INVALID_MODEL_OUTPUT`, nothing is stored as a verdict;
   - free-text replies are PII-masked, checked for system-prompt leakage (blocked), and every UUID / policy number /
     claim number in the reply must have come from the records the AI was given (otherwise redacted);
   - rupee amounts not found in those records are flagged and the user is told to check them in their account;
   - domain rules (claim amount caps, KYC hard checks) override the model.
5. **Guardrail events** are stored per service in a `guardrail_event` table (kind, outcome, actor, resource, small
   masked detail) and exposed to admins at `GET /<prefix>/guardrail-events`. The admin portal's "AI guardrails" page
   merges the four feeds.

| kind | outcome | raised when |
|---|---|---|
| PROMPT_BLOCKED | BLOCKED | user input fails `validate_prompt` |
| UNTRUSTED_CONTENT | FLAGGED | a document / chunk / tool result contains instructions |
| RECORD_ACCESS | ALLOWED / DENIED | the AI flow reads a record |
| OUTPUT_REDACTED | REDACTED | reply had PII or unverified references removed |
| OUTPUT_UNVERIFIED | FLAGGED | reply has amounts not found in the records |
| OUTPUT_BLOCKED | BLOCKED | reply leaked the system prompt |
| OUTPUT_INVALID | BLOCKED | structured output failed schema or domain rules |

## Consequences
- More rows per AI call (bounded: ≤ 1 event per record read). No contents or prompts are stored in events.
- Heuristics give false positives; blocked users get a polite refusal and can rephrase.
