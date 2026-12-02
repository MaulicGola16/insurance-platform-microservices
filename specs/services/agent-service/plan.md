# agent-service — Plan

## Stack & libraries
| Concern | Choice |
|---|---|
| Runtime | Python 3.14, FastAPI 0.163, Uvicorn 0.54 (`uvicorn app.main:app_from_env --factory`) |
| Validation | Pydantic 2.14 (`extra="forbid"`), pydantic-settings 2.16 |
| PostgreSQL | SQLAlchemy 2.1 async + asyncpg 0.32; Alembic 1.20 |
| HTTP | httpx 0.28 — platform tools and Azure OpenAI (no vendor SDK, no new dependencies) |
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

## Data
| Table | Notes |
|---|---|
| conversation | `user_id`, `role`, `title` (first 60 chars, masked); index (user_id, updated_at) |
| message | FK conversation (cascade); role ∈ user/assistant; `citations`, `tools_used` JSONB |
| agent_task | type/status CHECKs; indexes customer_id, (assigned_agent_id, status) |
| agent_audit | masked message, reply, tools, model, flagged |
