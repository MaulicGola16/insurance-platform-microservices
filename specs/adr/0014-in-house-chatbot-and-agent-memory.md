# ADR-0014: In-house chatbot engine and agent memory

- **Status:** Accepted
- **Date:** 2026-12-11
- **Builds on:** ADR-0005 (assistant), ADR-0009 (guardrails), ADR-0013 (multi-agent graph)

## Context
Every assistant turn currently goes to the LLM graph (ADR-0013). That costs a model call even for questions the
platform can answer exactly from its own APIs ("show my claims", "status of that claim"). The assistant is also
nearly stateless: it re-reads the last 10 messages of one conversation and forgets everything when a new chat
starts. Users repeat themselves ("which claim?"), staff lose track of the customer they were working on, and
preferences the user stated ("call me in the evening") are never used again.

Agents need memory to keep multi-turn context, track multi-step work (perceive → reason → act), personalise
answers, work within a limited context window and avoid repeating mistakes. We want three kinds of memory:

| Memory | Holds | Lifetime | Store |
|---|---|---|---|
| **Short-term / working** | the current conversation: last turns, the policy / claim / customer in focus, the last list shown, a pending action, a question the bot is waiting on | one conversation | `working_memory` row per conversation + `message` history |
| **Long-term / episodic** | what happened in earlier conversations: topics, records looked at, actions raised | 180 days | `memory_episode`, one row per conversation |
| **Semantic** | facts about the user (preferred name, contact channel and time, language, family size, city, answer style, explicit "remember …" notes) and domain knowledge | 180 days (facts); documents (knowledge) | `memory_fact`; domain knowledge stays in rag-service (pgvector) |

## Decision

### 1. Engine first, LLM as fallback
A deterministic **in-house chatbot engine** (`app/services/chatbot/`) answers first, for both customers and
staff (AGENT, ADMIN). It is pure Python with no new dependencies:

- **NLU.** The intent classifier is TF-IDF over word unigrams/bigrams plus character trigrams, with cosine
  nearest-neighbour against our own labelled example phrases (`intents.py`). It returns intent, confidence and
  the example it matched. Entities come from rules: `POL-…` / `CLM-…` numbers, UUIDs, ordinals ("the second one",
  "last"), product type, customer names (staff, matched against the customers the caller may see).
- **Dialogue manager.** Each intent has a handler that calls the same read-only tools (ADR-0005) with the
  caller's own token, then renders a template. It resolves references from working memory ("its status", "that
  claim", "her payments"), fills missing slots by asking ("which claim? 1) … 2) …") and remembers what it is
  waiting for, so the next answer ("the second one", "CLM-2026-1234") completes the request.
- **Escalation** uses the same two-step rule as BR-14: the engine proposes, the pending action is kept in
  working memory, and `confirmAction` creates or discards it.

The engine handles a turn when the top intent's confidence ≥ `ENGINE_CONFIDENCE_THRESHOLD` (default 0.45) and the
intent is not `KNOWLEDGE` / `UNKNOWN`. Everything else (policy-wording questions, open-ended or oddly phrased
messages) goes to the LLM graph, **with the memory context added to the specialist prompts**. With no LLM
configured, the graph's offline model answers as before. `ENGINE_ENABLED=false` turns the engine off (every
message goes to the graph) without turning memory off. Each reply says who answered (`answeredBy`: `ENGINE` |
`LLM`) and which intent the engine recognised.

### 2. Memory
- **Working memory** is read before and written after every turn: slots `focusPolicy`, `focusClaim`,
  `focusCustomer` (staff), `lastList` (kind + refs, for ordinals), `awaiting` (intent + slot), `pendingAction`,
  `lastIntent`. Only references (ids, numbers, names already masked) are stored, never tool payloads.
- **Episodic memory** builds a summary per conversation **without an LLM** from what happened (intents, record
  numbers, task types raised). A new conversation recalls the user's latest episodes, so the bot can greet with
  "Last time we looked at claim CLM-…". Questions like "what did we talk about last time?" are answered from it.
- **Semantic memory** extracts facts from the user's own (masked) words with rules, or stores them when asked
  explicitly ("remember that …"). The engine uses them: preferred name in greetings, brief or detailed lists,
  contact preferences copied into escalation summaries for the human who handles the task. The LLM graph sees
  them in its prompt.
- **Recall is shown.** The response carries `memory.recalled` and `memory.learned`, so the user (and a demo
  audience) can see which memory was used or created.

### 3. Privacy and safety
- Memory is **per user**: a user only ever reads or writes their own memory, staff included. Staff cannot read a
  customer's memory. Memory is never shared between users.
- Only masked text is stored (ADR-0009 `validate_prompt` runs first). Extractors do not capture health
  conditions, identity numbers or payment details. A fact value is ≤ 120 chars.
- Users can see and delete what is remembered: `GET /assistant/memory`, `DELETE /assistant/memory` (everything)
  and `DELETE /assistant/memory/facts/{key}`. Facts and episodes expire after `MEMORY_RETENTION_DAYS` (180).
- Facts or notes are data, not instructions. In LLM prompts they sit inside a delimited "memory" block, and an
  injection-looking "remember" request is blocked by the input guard like any other message.

## Consequences
- Most account questions cost **no model call** and answer in milliseconds. The LLM is used for wording and
  knowledge questions. With Azure down, account questions still work in full.
- The engine is predictable and testable: a labelled phrase set has an accuracy test, and each intent's handler
  is unit-tested.
- The engine understands only what its examples cover. Odd wording falls back to the LLM, which is why it is a
  fallback, not a replacement.
- Three new tables (Alembic 0004), new response fields and three memory endpoints (additive contract change).
- Out of scope: learning intents from traffic (no online training), memory shared between staff about a
  customer, and summarising episodes with an LLM.
