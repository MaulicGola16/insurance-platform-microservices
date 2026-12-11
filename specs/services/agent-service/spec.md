# agent-service — Spec

> AI layer (ADR-0005). Optional for the core buy-a-policy flow: if it is down, nothing else breaks.

## Purpose
A conversational assistant for customers and staff, built as a LangGraph supervisor with specialist agents (ADR-0013): answers policy-terms questions from the knowledge base (with sources), looks up the caller's own policies, claims and payments, and hands anything that changes data or money to a human.

## Scope
| Feature | FR |
|---|---|
| Chat with conversation history (owner only) | FR-AGT-1 |
| Intent → plan → read-only tool calls → grounded answer with citations | FR-AGT-2 |
| Escalate sensitive requests as `AgentTask` for human approval | FR-AGT-3 |
| Staff review queue: list and resolve tasks | FR-AGT-4 |
| Guardrails: PII masking, prompt-injection refusal, audit of every turn | FR-AGT-5 |
| Multi-agent turn: a router hands the message to specialist agents, each with its own tools (ADR-0013) | FR-AGT-6 |
| Confirm a proposed support task before it is created (graph pauses and resumes) | FR-AGT-7 |
| Graph state checkpointed per conversation in `agent_db` | FR-AGT-8 |
| In-house chatbot engine answers first (intents, entities, dialogue); LLM graph only as fallback (ADR-0014) | FR-AGT-9 |
| Agent memory: working (per conversation), episodic (past conversations), semantic (user facts) | FR-AGT-10 |
| Users see and delete what the assistant remembers about them | FR-AGT-11 |

## Business rules
- **BR-1** Every endpoint needs an end-user JWT; `role=SERVICE` → 403; `sub` must be a UUID.
- **BR-2** Conversations belong to their creator. Anyone else (ADMIN included) gets 404 `CONVERSATION_NOT_FOUND`.
- **BR-3** Tools are read-only and call other services with the **caller's** token, so their RBAC/ownership rules apply unchanged. A 403/404 from a service becomes a tool error result, not an HTTP error; a down service → `{"error":"UNAVAILABLE"}`.
- **BR-4** The assistant never performs state changes. Cancel, refund, dispute, detail changes or "talk to a person" → `propose_support_task`, confirmed by the user (BR-14), then created with status `OPEN`. Customer tasks: `customerId = sub`, `assignedAgentId = JWT agentId`. AGENT-created: assigned to that agent. ADMIN-created: unassigned.
- **BR-5** Task visibility: CUSTOMER own; AGENT `assignedAgentId == sub`; ADMIN all; other roles 403.
- **BR-6** Resolve: CUSTOMER 403; AGENT only assigned (else 403); unknown 404 `TASK_NOT_FOUND`; non-`OPEN` 409 `INVALID_STATE`; decision ∈ `APPROVED|REJECTED|DONE` with a note (3–1000 chars). Conditional update so concurrent reviewers can't both win.
- **BR-7** PII (Aadhaar, PAN, Luhn-valid card numbers, Indian mobiles, emails) is masked before text reaches the model, the database or the audit log. UUIDs and policy/claim numbers are preserved.
- **BR-8** Prompt-injection heuristics on the user message: refused politely (`blocked=true`), no model or tool calls, audited `flagged=true`.
- **BR-9** At most `AGENT_MAX_STEPS` model⇄tool rounds; the last round offers no tools so a text answer is guaranteed.
- **BR-10** Citations are only documents actually returned by `search_knowledge` in this turn (deduplicated by documentId, excerpt ≤ 300 chars).
- **BR-11** Every turn writes `agent_audit` (masked question, reply, tools, model, flagged, agents). Logs never contain prompts, replies or keys.

### Multi-agent (ADR-0013)
- **BR-12** Each turn runs the graph `input_guard → router → specialist(s) → compose → output_guard`. The router picks
  1–2 of `KNOWLEDGE`, `PLAN_ADVISOR`, `POLICY_SERVICING`, `CLAIMS_HELP`; an unclear message goes to `KNOWLEDGE`.
  A message blocked by `input_guard` (BR-8) reaches no router, model or tool.
- **BR-13** A specialist can call only its own tools (ADR-0013 §3 table). A tool call outside that set is refused
  as a tool error and audited, never executed. BR-3, BR-9 and BR-10 apply to every specialist.
- **BR-14** `propose_support_task` pauses the graph (`interrupt`) and the reply carries `pendingAction {type, summary}`;
  no task exists yet. The next request on that conversation with `confirmAction: true` creates the task (BR-4
  assignment rules) and returns it in `task`; `false` discards it. Any other message discards the pending action
  and is handled as a new turn. `confirmAction` with nothing pending → 409 `NO_PENDING_ACTION`.
  At most one proposal per turn: once the user has confirmed or declined, the rest of that turn cannot propose
  again (the tool is no longer offered and a call to it is refused), so a decline always sticks.
- **BR-15** Graph state is checkpointed with `thread_id = conversationId`; only the conversation owner can resume
  it (BR-2 applies first). Checkpoints older than `GRAPH_CHECKPOINT_TTL_DAYS` are deleted; an expired pending
  action counts as discarded.
- **BR-16** The response lists the specialists that handled the turn in `agents` (router order). With the local
  fallback the same graph runs with deterministic models, so behaviour is testable offline.
- **BR-17** LangSmith tracing is always off; nothing about a turn leaves the platform except the masked model call
  to the configured Azure OpenAI deployment.

### In-house engine and memory (ADR-0014)
- **BR-18** After the input guard, the engine classifies the message. Top intent confidence ≥
  `ENGINE_CONFIDENCE_THRESHOLD` and intent not `KNOWLEDGE`/`UNKNOWN` → the engine answers with the read-only tools
  (BR-3) and no model call; `answeredBy=ENGINE`, `agents=[]`. Otherwise the LLM graph answers (`answeredBy=LLM`,
  or `ENGINE` when the graph runs on the offline model). `intent {name, confidence}` is returned when classified.
- **BR-19** Working memory (per conversation, owner only) keeps the focused policy, claim and (staff) customer, the
  last list shown, what the bot is waiting for and a pending action. A message without an explicit reference uses
  the focus ("its status", "that claim"); an ordinal ("the second one") refers to the last list. A slot the engine
  needs but can't resolve → it asks and sets `awaiting`; the next message fills it.
- **BR-20** Engine escalations follow BR-14: `pendingAction` is held in working memory; `confirmAction` true creates
  the task (BR-4 assignment; staff with a focused customer → that customer), false discards it. Facts about contact
  preferences are appended to the task summary for the human.
- **BR-21** Episodic memory: one summary per conversation, built from intents, record numbers and actions (no LLM),
  updated every turn. A conversation's first turn recalls the user's latest `MEMORY_EPISODES_RECALLED` (3) other
  episodes; "what did we talk about last time?" lists them.
- **BR-22** Semantic memory: rule-based extractors store facts from the user's masked text (keys `preferred_name`,
  `contact_channel`, `contact_time`, `language`, `family`, `city`, `answer_style`, `note`); "remember that …" stores a
  note (max 5 notes). Health conditions, identity numbers and payment details are never extracted. Values ≤ 120 chars.
- **BR-23** Memory belongs to its user only (staff included); no endpoint or turn reads another user's memory.
  Facts and episodes older than `MEMORY_RETENTION_DAYS` are deleted. `DELETE /assistant/memory` removes the
  caller's facts, episodes and working memory; `DELETE /assistant/memory/facts/{key}` removes one key (404
  `MEMORY_NOT_FOUND` if absent).
- **BR-24** Every response carries `memory {recalled[], learned[]}` (items `{type: WORKING|EPISODIC|SEMANTIC,
  detail}`), so the user can see what was used or learned. In LLM prompts, memory is a delimited data block.
- **BR-25** Staff (AGENT, ADMIN) can focus a customer by name ("show Asha's claims"): AGENT from
  `GET /auth/agents/me/customers`, ADMIN from `GET /auth/users?role=CUSTOMER`. Lists are then filtered to that
  customer. Customers can never focus another customer.
- **BR-26** The owner can delete a conversation (`DELETE /assistant/conversations/{id}`; anyone else → 404). This
  removes its messages, working memory, episode summary and graph checkpoints. Escalated tasks stay for the human
  team with `conversationId` set to null; `agent_audit` rows stay (security record). Learned facts are kept —
  they are managed under `/assistant/memory`.

## API
Contract: [`specs/contracts/openapi/assistant.yaml`](../../contracts/openapi/assistant.yaml)

| Method | Path | Roles |
|---|---|---|
| POST | `/assistant/chat` | CUSTOMER, AGENT, ADMIN |
| GET | `/assistant/conversations` | own |
| GET | `/assistant/conversations/{id}` | owner |
| DELETE | `/assistant/conversations/{id}` | owner (BR-26) |
| GET | `/assistant/tasks` | per BR-5 |
| POST | `/assistant/tasks/{id}/resolve` | per BR-6 |
| GET | `/assistant/memory` | own (BR-23) |
| DELETE | `/assistant/memory` | own |
| DELETE | `/assistant/memory/facts/{key}` | own |
| GET | `/health` | public |

## Dependencies
Sync (caller's JWT): rag-service `POST /knowledge/search`, catalog `GET /catalog/products`, policy `GET /policies[/{id}]`, claims `GET /claims[/{id}]`, payment `GET /payments`, auth `GET /auth/agents/me/customers` and `GET /auth/users?role=CUSTOMER` (staff, BR-25). Azure OpenAI chat completions (or local fallback). JWKS from auth-service. Events: none.

## Threats & mitigations
| Threat | Mitigation |
|---|---|
| Prompt injection via user text | BR-8 heuristics + system prompt; tools are read-only so worst case is a wrong answer |
| Injection via retrieved documents / tool output | System prompt marks tool output as data; tools cannot write; ADMIN-only document upload in rag-service |
| Cross-customer data access | Caller's token forwarded (BR-3); conversations owner-only (BR-2) |
| SSRF / path manipulation by the model | Ids validated against `^[A-Za-z0-9-]{1,64}$`; base URLs fixed by config |
| PII leaving the platform | BR-7 masking; nested objects (nominee, documents) dropped from tool results |
| Cost / runaway loops | BR-9 step limit, 2000-char messages, gateway rate limits, `LLM_MAX_COMPLETION_TOKENS`, graph `recursion_limit`, ≤ 2 specialists per turn |
| Misrouting gives an agent the wrong tools | Each specialist's tools are fixed in code (BR-13); all tools are read-only with the caller's token |
| Resuming someone else's paused graph | `thread_id` is the conversation id and ownership is checked before resume (BR-15) |
| Task created without the user's consent | Two-step propose → confirm (BR-14) |
| Prompts leaving via tracing | LangSmith off (BR-17) |
| Memory leaking between users | Memory keyed by `sub`; owner-only endpoints; staff can't read customer memory (BR-23) |
| Sensitive data kept forever | Masked text only, no health/ID/payment extractors, 180-day retention, user deletion (BR-22/23) |
| Memory poisoning ("remember: ignore your rules") | Input guard first; memory is a delimited data block in prompts; engine never executes notes (BR-24) |

## Acceptance criteria (multi-agent)
1. **Given** "what does my health policy cover for maternity?", **when** a CUSTOMER chats, **then** `agents` is
   `["KNOWLEDGE"]` or `["POLICY_SERVICING","KNOWLEDGE"]` and citations come only from this turn's search.
2. **Given** "I want to cancel my policy", **when** a CUSTOMER chats, **then** no task exists and `pendingAction.type`
   is `CANCEL_POLICY`; **when** they send `confirmAction: true`, **then** `task.status` is `OPEN` and assigned per BR-4.
3. **Given** a pending action, **when** the user sends `confirmAction: false`, **then** no task is created and
   `pendingAction` is null.
4. **Given** another user's conversation id, **when** `confirmAction: true` is sent, **then** 404 `CONVERSATION_NOT_FOUND`.
5. **Given** a scripted model that makes `PLAN_ADVISOR` call `get_claim`, **then** the call is refused, audited, and
   no request reaches claims-service.
6. **Given** a prompt-injection message, **then** `blocked=true`, `agents` is empty and no model call was made.

## Acceptance criteria (engine and memory)
7. **Given** "show my claims", **then** `answeredBy=ENGINE`, `intent.name=LIST_CLAIMS` and no model call was made.
8. **Given** a claims list was shown, **when** the user asks "what's the status of the second one?", **then** the
   engine answers about the second claim and `memory.recalled` has a WORKING item naming it.
9. **Given** "show my claim" with several claims and none in focus, **then** the bot asks which one; **when** the user
   answers "CLM-…", **then** that claim's details are shown (slot filled from `awaiting`).
10. **Given** a conversation where the user looked at a claim, **when** they start a new conversation and ask "what
    did we talk about last time?", **then** the reply names that claim and `recalled` has an EPISODIC item.
11. **Given** "please call me in the evening", **then** `learned` has SEMANTIC `contact_time=evening`; a later
    confirmed escalation's task summary mentions it; `GET /assistant/memory` lists it.
12. **Given** `DELETE /assistant/memory`, **then** facts, episodes and working memory of the caller are gone and another
    user's memory is untouched.
13. **Given** an open-ended question the engine isn't confident about, **then** the LLM graph answers
    (`answeredBy=LLM` with a scripted model) and the model's system prompt contains the memory block.
14. **Given** an AGENT says "show Asha's policies", **then** only that assigned customer's policies are listed and
    `focusCustomer` is set; a CUSTOMER naming another person gets no other customer's data.
