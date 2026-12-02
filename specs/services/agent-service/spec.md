# agent-service — Spec

> AI layer (ADR-0005). Optional for the core buy-a-policy flow: if it is down, nothing else breaks.

## Purpose
A conversational assistant for customers and staff: answers policy-terms questions from the knowledge base (with sources), looks up the caller's own policies, claims and payments, and hands anything that changes data or money to a human.

## Scope
| Feature | FR |
|---|---|
| Chat with conversation history (owner only) | FR-AGT-1 |
| Intent → plan → read-only tool calls → grounded answer with citations | FR-AGT-2 |
| Escalate sensitive requests as `AgentTask` for human approval | FR-AGT-3 |
| Staff review queue: list and resolve tasks | FR-AGT-4 |
| Guardrails: PII masking, prompt-injection refusal, audit of every turn | FR-AGT-5 |

## Business rules
- **BR-1** Every endpoint needs an end-user JWT; `role=SERVICE` → 403; `sub` must be a UUID.
- **BR-2** Conversations belong to their creator. Anyone else (ADMIN included) gets 404 `CONVERSATION_NOT_FOUND`.
- **BR-3** Tools are read-only and call other services with the **caller's** token, so their RBAC/ownership rules apply unchanged. A 403/404 from a service becomes a tool error result, not an HTTP error; a down service → `{"error":"UNAVAILABLE"}`.
- **BR-4** The assistant never performs state changes. Cancel, refund, dispute, detail changes or "talk to a person" → `create_support_task` (status `OPEN`). Customer tasks: `customerId = sub`, `assignedAgentId = JWT agentId`. AGENT-created: assigned to that agent. ADMIN-created: unassigned.
- **BR-5** Task visibility: CUSTOMER own; AGENT `assignedAgentId == sub`; ADMIN all; other roles 403.
- **BR-6** Resolve: CUSTOMER 403; AGENT only assigned (else 403); unknown 404 `TASK_NOT_FOUND`; non-`OPEN` 409 `INVALID_STATE`; decision ∈ `APPROVED|REJECTED|DONE` with a note (3–1000 chars). Conditional update so concurrent reviewers can't both win.
- **BR-7** PII (Aadhaar, PAN, Luhn-valid card numbers, Indian mobiles, emails) is masked before text reaches the model, the database or the audit log. UUIDs and policy/claim numbers are preserved.
- **BR-8** Prompt-injection heuristics on the user message: refused politely (`blocked=true`), no model or tool calls, audited `flagged=true`.
- **BR-9** At most `AGENT_MAX_STEPS` model⇄tool rounds; the last round offers no tools so a text answer is guaranteed.
- **BR-10** Citations are only documents actually returned by `search_knowledge` in this turn (deduplicated by documentId, excerpt ≤ 300 chars).
- **BR-11** Every turn writes `agent_audit` (masked question, reply, tools, model, flagged). Logs never contain prompts, replies or keys.

## API
Contract: [`specs/contracts/openapi/assistant.yaml`](../../contracts/openapi/assistant.yaml)

| Method | Path | Roles |
|---|---|---|
| POST | `/assistant/chat` | CUSTOMER, AGENT, ADMIN |
| GET | `/assistant/conversations` | own |
| GET | `/assistant/conversations/{id}` | owner |
| GET | `/assistant/tasks` | per BR-5 |
| POST | `/assistant/tasks/{id}/resolve` | per BR-6 |
| GET | `/health` | public |

## Dependencies
Sync (caller's JWT): rag-service `POST /knowledge/search`, catalog `GET /catalog/products`, policy `GET /policies[/{id}]`, claims `GET /claims[/{id}]`, payment `GET /payments`. Azure OpenAI chat completions (or local fallback). JWKS from auth-service. Events: none.

## Threats & mitigations
| Threat | Mitigation |
|---|---|
| Prompt injection via user text | BR-8 heuristics + system prompt; tools are read-only so worst case is a wrong answer |
| Injection via retrieved documents / tool output | System prompt marks tool output as data; tools cannot write; ADMIN-only document upload in rag-service |
| Cross-customer data access | Caller's token forwarded (BR-3); conversations owner-only (BR-2) |
| SSRF / path manipulation by the model | Ids validated against `^[A-Za-z0-9-]{1,64}$`; base URLs fixed by config |
| PII leaving the platform | BR-7 masking; nested objects (nominee, documents) dropped from tool results |
| Cost / runaway loops | BR-9 step limit, 2000-char messages, gateway rate limits, `LLM_MAX_COMPLETION_TOKENS` |
