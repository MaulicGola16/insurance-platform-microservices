# rag-service — Spec

> ADR-0005. Knowledge base and grounded Q&A for the customer/admin assistants and agent-service.

## Purpose
Let ADMIN publish policy wordings, T&Cs, claim guides, FAQs and internal SOPs; let any signed-in user search them and get short answers that cite their sources, without the model inventing coverage.

## Scope
| Feature | FR |
|---|---|
| Upload PDF / text / Markdown, extract, chunk, embed, store in pgvector | FR-RAG-1 |
| List, view, delete documents; re-embed after a model change | FR-RAG-2 |
| Role-scoped similarity search (top-k, product/plan filters) | FR-RAG-3 |
| Grounded answers with citations, audited | FR-RAG-4 |
| Works offline (local fallback) and with Azure OpenAI deployments | FR-RAG-5 |

## Business rules
- **BR-1** Only ADMIN uploads, deletes and reindexes. AGENT and ADMIN can list/view documents.
- **BR-2** `audience` PUBLIC → all end-user roles; STAFF → AGENT and ADMIN only. SERVICE tokens are refused (403): knowledge is always read on behalf of a person (agent-service forwards the user's JWT).
- **BR-3** File type from magic bytes: `%PDF-` → PDF; otherwise must decode as UTF-8 without NUL bytes → text/Markdown; else 415 `UNSUPPORTED_MEDIA_TYPE`. ≤ 10 MB (413). No extractable text → 422 `NO_TEXT_EXTRACTED` (scanned PDFs: OCR is out of scope for v1).
- **BR-4** Chunks ~900 characters on paragraph/sentence boundaries with ~150 characters overlap; each chunk stores the embedding model that produced it.
- **BR-5** Search compares only chunks with `embedding_model` = current model; `productType`/`planId` filters also match general (NULL) documents. `score = 1 − cosine distance`.
- **BR-6** Ask: mask PII in the question → if it looks like prompt injection, refuse (audit `flagged=true`) → retrieve → drop chunks below the min score or containing injection text → none left: `grounded=false`, no model call → else answer from numbered context only, cite `[n]`, return the cited chunks as citations (excerpt ≤ 300 chars).
- **BR-7** Every ask writes `rag_audit` (user, role, masked question, answer, source ids + scores, model, flagged).
- **BR-8** Sample documents (`python -m app.seed`) are idempotent by title and clearly marked as sample content.

## API
Contract: [`specs/contracts/openapi/knowledge.yaml`](../../contracts/openapi/knowledge.yaml). Gateway prefix `/api/knowledge/**` (JWT; 10 MB body on `POST /api/knowledge/documents`).

## Errors
| Case | Status | Code |
|---|---|---|
| Bad body / form field | 400 | `VALIDATION_ERROR` |
| Missing/invalid JWT | 401 | `UNAUTHENTICATED` |
| Wrong role / SERVICE token | 403 | `FORBIDDEN` |
| Unknown document | 404 | `DOCUMENT_NOT_FOUND` |
| File > 10 MB | 413 | `PAYLOAD_TOO_LARGE` |
| Not PDF/text | 415 | `UNSUPPORTED_MEDIA_TYPE` |
| No text | 422 | `NO_TEXT_EXTRACTED` |
| Azure OpenAI down / throttled after retries | 503 | `DEPENDENCY_UNAVAILABLE` |

## Threat notes
Prompt injection via questions or poisoned documents (heuristics + context-as-data system prompt + ADMIN-only upload); PII leakage to the model provider (masking); cross-role leakage of STAFF SOPs (SQL filter, tested); cost abuse (gateway rate limits, `max_completion_tokens`).
