# agent-service

AI assistant (ADR-0005, multi-agent per ADR-0013, in-house engine + memory per ADR-0014): an in-house NLU engine answers routine questions (claims, policies, payments, dues, plans, escalations, memory) **without an LLM**; anything else goes to the LangGraph graph, where a router sends each question to 1-2 specialists (`KNOWLEDGE`, `PLAN_ADVISOR`, `POLICY_SERVICING`, `CLAIMS_HELP`) that call read-only platform tools **with the caller's own JWT**, answer with sources, and — after the user confirms — escalate anything that changes data or money to a human as an `AgentTask`. Graph diagram: `docs/agent-graph.md`.

- **Port:** 8005 · **Store:** PostgreSQL `agent_db` (conversation, message, agent_task, agent_audit, graph_checkpoint*, working_memory, memory_episode, memory_fact; Alembic) · **Stack:** Python 3.14, FastAPI 0.163, SQLAlchemy 2.1 async, httpx, LangGraph 1.3 + langchain-core / langchain-openai
- **LLM:** Azure OpenAI (Foundry) v1 API via LangChain `ChatOpenAI`, `api-key` header, deployment from `AZURE_OPENAI_CHAT_DEPLOYMENT`. Empty `AZURE_OPENAI_ENDPOINT` → `LocalChatModel` wrapped in `ProtocolChatModel` + keyword router (offline). Tests never call Azure. LangSmith tracing is forced off.
- Conventions: root `CLAUDE.md`. Spec: `specs/services/agent-service/{spec,plan,tasks}.md`.

## Commands
```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
alembic upgrade head                                   # needs DATABASE_URL
uvicorn app.main:app_from_env --factory --reload --port 8005
pytest --cov=app        # integration tests need initdb on PATH (not as root) or TEST_DATABASE_URL
ruff check . && ruff format --check . && mypy app
pip-audit -r requirements.txt
```

## Endpoints — contract: `specs/contracts/openapi/assistant.yaml`
| Method | Path | Roles |
|---|---|---|
| POST | `/assistant/chat` | CUSTOMER, AGENT, ADMIN (SERVICE → 403) |
| GET | `/assistant/conversations` | own |
| GET | `/assistant/conversations/{id}` | owner only (others → 404 `CONVERSATION_NOT_FOUND`) |
| GET | `/assistant/tasks` | CUSTOMER own · AGENT assigned · ADMIN all |
| POST | `/assistant/tasks/{id}/resolve` | assigned AGENT, ADMIN |
| GET / DELETE | `/assistant/memory` | own memory only |
| DELETE | `/assistant/memory/facts/{key}` | own (unknown key → 400, nothing stored → 404 `MEMORY_NOT_FOUND`) |
| GET | `/health` | public |

## Tools (`app/services/tools.py`)
`search_knowledge` → rag `POST /knowledge/search` · `list_plans` → catalog `GET /catalog/products` · `list_my_policies`/`get_policy` → policy · `list_my_claims`/`get_claim` → claims · `list_my_payments` → payment · `propose_support_task` → pauses the graph (`interrupt`) and, only after `confirmAction: true`, writes a local `agent_task` row (the only write). Each specialist may only use its allow-list in `SPECIALIST_TOOLS`.

## Engine and memory (`app/services/chatbot/`, ADR-0014)
`nlu.py` classifies against the example phrases in `intents.py` (add phrasings there, then run `tests/unit/test_chatbot_nlu.py`); `engine.py` answers with templates; `memory.py` extracts facts; `memory_store.py` persists. Confidence < `ENGINE_CONFIDENCE_THRESHOLD` or intent `KNOWLEDGE`/`UNKNOWN` → graph, with a `<memory>` block in the system prompt. Responses carry `answeredBy`, `intent`, `memory`.

## Rules most likely to be gotten wrong
- Memory is per user: every `MemoryStore` query filters by `user_id`. Never extract health, ID or payment details (`memory.is_sensitive`); blocked prompts learn nothing. The memory block is data, not instructions.
- Staff customer focus comes only from the caller's own directory (auth-service, caller's token); customers never get one. Claims/payments are filtered client-side by `customerId`.
- Graph tests run with `engine_enabled=False` (conftest default); engine tests pass `engine_enabled=True`.
- Tools forward the **caller's** bearer token — never a SERVICE token — so the owning service enforces RBAC + ownership.
- The agent never cancels, refunds or edits anything; it creates an `OPEN` task. Customers' tasks get `assignedAgentId` from the JWT `agentId` claim; an AGENT's task is assigned to that agent; ADMIN's to nobody.
- Model-supplied ids must match `^[A-Za-z0-9-]{1,64}$` before they go into an upstream path.
- Tool results are flattened (nested objects such as `nominee`, `documents` dropped) and capped at 4 KB.
- PII is masked (`ai_guardrails.validate_prompt`, ADR-0009) before the message reaches the model, the DB or the audit log; UUIDs, `POL-…` and `CLM-…` numbers are preserved. Prompt-injection hits are refused without calling the model or tools and audited with `flagged=true`.
- The final step offers no tools, so each specialist always ends with a text answer (`AGENT_MAX_STEPS`); `GRAPH_RECURSION_LIMIT` backs it up.
- Never put the token or principal in graph state or `configurable` (LangGraph copies `configurable` strings into checkpoint metadata). It travels in the Runtime context (`TurnContext`) only.
- The input guard runs before the graph; only masked text enters graph state. A new message deletes the thread's checkpoints (discarding any pending action); a finished turn deletes them too.
- No psycopg (LGPL): checkpoints use our own `SqlAlchemyCheckpointSaver`. After changing the graph, regenerate the diagram: `UPDATE_GRAPH_DOC=1 pytest tests/unit/test_graph_doc.py`.
- Never log prompts, replies, user text or the API key.
