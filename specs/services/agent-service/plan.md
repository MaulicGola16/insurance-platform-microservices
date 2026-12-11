# agent-service — Plan

## Stack & libraries
| Concern | Choice |
|---|---|
| Runtime | Python 3.14, FastAPI 0.163, Uvicorn 0.54 (`uvicorn app.main:app_from_env --factory`) |
| Validation | Pydantic 2.14 (`extra="forbid"`), pydantic-settings 2.16 |
| PostgreSQL | SQLAlchemy 2.1 async + asyncpg 0.32; Alembic 1.20 |
| HTTP | httpx 0.28 — platform tools |
| Agents (ADR-0013) | langgraph 1.3.x (graph, `interrupt`, `BaseCheckpointSaver`), langchain-core 1.9.x (messages, `@tool`, `BaseChatModel`), langchain-openai 1.8.x (`ChatOpenAI` on the Azure v1 endpoint). Exact pins at implementation; no psycopg, no LangSmith |
| JWT | PyJWT 2.15 (`KeyResolver` protocol as in quote-service; `agentId` claim read into `Principal`) |
| Tests | pytest + pytest-asyncio, real PostgreSQL, `httpx.MockTransport` for every upstream, `ScriptedModel` fake LLM, `openapi-schema-validator` against the contract |

## Layout
```
app/
  main.py                 create_app(settings, deps) / app_from_env; build_model() picks Azure or local
  core/                   config, errors, logging (correlationId), security (require_user)
  api/assistant.py        thin routers; api/health.py
  schemas/assistant.py    ChatRequest, ResolveRequest
  models/tables.py        conversation, message, agent_task, agent_audit
  services/
    guardrails.py         mask_pii, detect_prompt_injection (pure)
    llm.py                ChatModel protocol, AzureOpenAIChat, LocalChatModel, ToolCall/ModelReply
    tools.py              TOOL_SPECS (function-calling JSON schemas) + ToolRunner executors
    store.py              DB access only
    agent.py              AssistantService: chat loop, conversations, task rules
```

## Chat turn
1. Load the conversation (owner check) or allocate a new id.
2. Mask PII; if injection detected → refusal, persist, audit (flagged), return.
3. Transcript = system prompt (+role) + last `CONVERSATION_HISTORY_TURNS` turns + masked message.
4. Loop ≤ `AGENT_MAX_STEPS`: `model.complete(transcript, TOOL_SPECS)`; tool calls → `ToolRunner.run` (caller's token) → `role=tool` messages; final round with no tools.
5. One transaction: create/touch conversation, user + assistant messages, audit row.

## Azure OpenAI
`POST {endpoint}/openai/v1/chat/completions`, header `api-key`, body `{model: <deployment>, messages, tools, tool_choice:"auto", max_completion_tokens}` (no temperature — reasoning models reject it). Endpoint normalised (`/`, `/openai`, `/openai/v1` stripped). 429/5xx/transport errors retried twice (honours `retry-after` ≤ 5 s); final failure → 503 `DEPENDENCY_UNAVAILABLE`. A `content_filter` 400 becomes a polite refusal.

## Multi-agent graph (ADR-0013)
Modules (`agent.py` keeps guardrails, persistence and task rules, and runs the graph instead of its own loop):
```
app/services/
  graph/
    routing.py        keyword_route (offline, deterministic) · Route (1-2 agents) · LlmRouter: Azure
                      with_structured_output(Route, json_schema, strict); any error/empty → keyword_route
    build.py          TurnState (TypedDict, operator.add lists for answers/tools/citations/events/signals/refs)
                      TurnContext (Runtime context: principal, ToolRunner, create_task, model, router, max_steps;
                      never checkpointed) · nodes router → specialist ⇄ tools → compose → output_guard
    checkpoint.py     SqlAlchemyCheckpointSaver(BaseCheckpointSaver): asyncpg via SQLAlchemy, storage model of
                      LangGraph's InMemorySaver (checkpoint / per-channel blobs / pending writes), JsonPlus serde;
                      adelete_thread, delete_expired(now, ttl_days)
  lc_models.py        ProtocolChatModel(BaseChatModel) wraps the existing ChatModel protocol (LocalChatModel offline,
                      ScriptedModel in tests) · build_chat_model → ChatOpenAI(base_url=<endpoint>/openai/v1, api-key
                      header, model=<deployment>, max_completion_tokens, use_responses_api=False) · call_model maps
                      content_filter → refusal text, other OpenAI errors → 503
  tools.py            unchanged executors; SPECIALIST_TOOLS allow-lists; TOOLS_BY_NAME
```
There is no separate LangChain tool layer: the `tools` node calls `ToolRunner` directly with the caller's
principal from the Runtime context, so the token never enters graph state, `configurable` or a checkpoint
(LangGraph copies string `configurable` values into checkpoint metadata).

Turn flow:
1. Owner check (BR-2). `validate_prompt` runs **before** the graph: a blocked message never reaches the graph,
   the model or a checkpoint, and only masked text is put into graph state.
2. `confirmAction` present → `aget_state`; no interrupt pending → 409 `NO_PENDING_ACTION`; else
   `ainvoke(Command(resume=confirmAction))` with `thread_id = conversationId`. Only events/tools/citations added
   after the pause are reported for this turn.
3. New message → `adelete_thread` (discards anything still pending), then `ainvoke(initial_state)`.
4. `router`: unknown names dropped, de-duplicated, max 2, empty → `KNOWLEDGE`.
5. Specialists run in router order, each ≤ `AGENT_MAX_STEPS` model rounds (last round offers no tools). A tool
   outside the allow-list → `{"error":"NOT_ALLOWED"}` to the model + `RECORD_ACCESS DENIED` guardrail event with
   `resourceType=TOOL_NOT_ALLOWED`, no upstream call (BR-13).
6. `propose_support_task` → `interrupt({type, summary})`; confirm → task created by the existing executor;
   decline → `{"discarded": true}`.
7. `compose` joins specialist answers; `output_guard` → `check_output`. Interrupted result → `pendingAction` and a
   confirmation question; completed turn → thread deleted. Persistence as before, audit gets `agents`.
8. `GraphRecursionError` → fallback reply. TTL cleanup (`delete_expired`) runs at most hourly on a new turn.

Config: `GRAPH_RECURSION_LIMIT` (default 40, 10-200), `GRAPH_CHECKPOINT_TTL_DAYS` (30, 1-365);
`LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` / `LANGCHAIN_TRACING` forced to `false` in `config.py` and the Dockerfile.

Testing: the existing `ScriptedModel` drives the graph through `ProtocolChatModel`; `tests/integration/test_multi_agent.py`
covers acceptance criteria 1-6, restart, token-not-in-checkpoint and TTL; `test_checkpoint_saver.py` checks the
saver gives the same results and state history as `InMemorySaver`; `test_lc_models.py` checks the Azure request
shape with an httpx mock transport; `test_graph_doc.py` keeps `docs/agent-graph.md` equal to `draw_mermaid()`.

## In-house engine and memory (ADR-0014)
Layout: `app/services/chatbot/` — `intents.py` (labelled example phrases per intent), `nlu.py` (TF-IDF over word
unigrams/bigrams + char trigrams, cosine nearest example, plus high-precision cue rules; entity extraction:
`POL-…`/`CLM-…` numbers, UUIDs, ordinals, product type, customer names from the caller's directory),
`memory.py` (working-memory dataclass, rule-based fact extractors that refuse sensitive text, episode summaries,
the `<memory>` prompt block), `engine.py` (`ChatEngine.respond` / `confirm`, one handler per intent).
`app/services/memory_store.py` holds every memory query, always filtered by `user_id`.

Turn: guard → load memory (working slots of this conversation, facts, last `MEMORY_EPISODES_RECALLED` episodes of
other conversations) → extract stated facts → staff only: customer directory (`GET /auth/agents/me/customers` or
`GET /auth/users?role=CUSTOMER`, caller's token) → `ChatEngine.respond` → if `None`, the graph runs with
`state.memory` appended to each specialist's system prompt → persist turn → write back working memory, new facts,
episode. `confirmAction` first checks `pendingAction` in working memory (engine escalation), then a graph interrupt.
Blocked prompts learn nothing; "forget me" deletes all three memories and keeps nothing of that turn.

Config: `ENGINE_ENABLED` (true; false sends every message to the graph — graph tests use this),
`ENGINE_CONFIDENCE_THRESHOLD` (0.45), `MEMORY_RETENTION_DAYS` (180, swept with the hourly checkpoint cleanup),
`MEMORY_EPISODES_RECALLED` (3), `AUTH_SERVICE_URL`. Audit `model` is `nexora-engine` for engine turns.

Testing: `tests/unit/test_chatbot_nlu.py` (held-out phrasing accuracy ≥ 90%, out-of-scope below threshold,
entities, fact extractors, sensitive refusals); `tests/integration/test_chatbot_engine.py` (acceptance criteria
7-14, forget endpoints, retention, blocked prompts).

## Data
| Table | Notes |
|---|---|
| graph_checkpoint | PK (thread_id, checkpoint_ns, checkpoint_id); `parent_checkpoint_id`, `type`, `checkpoint` BYTEA, `metadata_type`, `metadata` BYTEA, `created_at` (indexed, TTL) |
| graph_checkpoint_blob | PK (thread_id, checkpoint_ns, channel, version); `type`, `blob` BYTEA (channel values) |
| graph_checkpoint_write | PK (thread_id, checkpoint_ns, checkpoint_id, task_id, idx); `task_path`, `channel`, `type`, `value` BYTEA |
| conversation | `user_id`, `role`, `title` (first 60 chars, masked); index (user_id, updated_at) |
| message | FK conversation (cascade); role ∈ user/assistant; `citations`, `tools_used` JSONB |
| agent_task | type/status CHECKs; indexes customer_id, (assigned_agent_id, status) |
| agent_audit | masked message, reply, tools, model, flagged; `agents` JSONB (ADR-0013) |
| working_memory | PK conversation_id; `user_id`, `slots` JSONB (focus, last list, awaiting, pending action, events) |
| memory_episode | PK conversation_id; `user_id`, `role`, `summary`, `events` JSONB; index (user_id, updated_at) |
| memory_fact | `user_id`, `key` (CHECK: 8 keys), `value` ≤ 120 chars, `source` STATED/EXPLICIT; one per key except `note` (≤ 5) |
