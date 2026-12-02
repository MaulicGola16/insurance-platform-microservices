# agent-service — Tasks

## Phase 1 — Scaffold
- [x] T-01 Folder layout per plan; pinned `requirements.txt` (quote-service pins minus redis/tenacity); `Dockerfile` (non-root, slim, `alembic upgrade head` then uvicorn on 8005).
- [x] T-02 `core/config.py` (all env vars, Azure settings, `llm_enabled`) + `.env.example` with dummy values.
- [x] T-03 Logging with correlationId middleware; error shape; exception handlers; `CONVERSATION_NOT_FOUND`, `TASK_NOT_FOUND`, `INVALID_STATE`.
- [x] T-04 `GET /health` (postgres + llm backend); test.

## Phase 2 — Data
- [x] T-05 Models `conversation`, `message`, `agent_task`, `agent_audit`.
- [x] T-06 Alembic 0001 with constraints and indexes; upgrade → downgrade → upgrade verified.

## Phase 3 — Guardrails & models
- [x] T-07 `guardrails.py`: PII masking (ids preserved, Luhn for cards) + prompt-injection heuristics; unit tests.
- [x] T-08 `AzureOpenAIChat`: v1 API, `api-key`, tools, endpoint normalisation, retries, 503 mapping, content filter; MockTransport tests incl. tool-call round trip.
- [x] T-09 `LocalChatModel`: keyword routing + result summaries; unit tests.

## Phase 4 — Tools
- [x] T-10 `TOOL_SPECS` + `ToolRunner` (caller's token, id validation, flatten + 4 KB cap, 403/404/down mapping); tests against stub upstreams.
- [x] T-11 `create_support_task` with assignment rules (BR-4); tests.

## Phase 5 — API (FR-AGT-1..5)
- [x] T-12 `POST /assistant/chat` loop with step limit, citations, persistence, audit; tests (new/continue, history, scripted LLM, step limit, outage 503).
- [x] T-13 Conversations list/get, owner-only 404; tests.
- [x] T-14 Tasks list per role + resolve rules incl. 409 race guard; tests.
- [x] T-15 Auth: missing/invalid token 401, SERVICE 403, non-UUID sub 401; tests.
- [x] T-16 Responses validated against `assistant.yaml`.

## Phase 6 — Quality
- [x] T-17 Coverage ≥ 70% (95%), ruff + format + mypy clean, pip-audit clean.
- [ ] T-18 Docker image build + Trivy scan (blocked locally by Docker Hub rate limit).
- [ ] T-19 Live smoke test against the Foundry deployment (needs `AZURE_OPENAI_*` in `.env`).
