# ADR-0005: AI services — RAG + agent on Azure OpenAI (Foundry), pgvector in PostgreSQL

- **Status:** Accepted — amends ADR-0004 ("no AI/LLM API")
- **Date:** 2026-12-02

## Context
The target architecture adds a policy Q&A assistant (RAG over policy wordings, T&Cs, claim guides, SOPs) and an
agent that answers account questions ("what's my claim status?") by calling platform APIs, escalating sensitive
actions to a human. The project owner has an Azure AI Foundry resource with Azure OpenAI deployments.
ADR-0004 assumed no LLM API; it must still be possible to run, test and demo everything offline.

## Decision
1. **Two new services** (Python 3.14 + FastAPI, same conventions as `services/quote-service`):

   | Service | Port | Public prefix | Database |
   |---|---|---|---|
   | rag-service | 8004 | `/api/knowledge/**` | PostgreSQL `rag_db` + **pgvector** |
   | agent-service | 8005 | `/api/assistant/**` | PostgreSQL `agent_db` |

2. **LLM provider: Azure OpenAI via the OpenAI-compatible v1 API** (`{AZURE_OPENAI_ENDPOINT}/openai/v1/…`,
   header `api-key`). Called with plain `httpx` (already a dependency), no vendor SDK (agent-service and
   claims-service: LangChain's `ChatOpenAI` on the same endpoint, ADR-0013). Model choice is
   configuration only: `AZURE_OPENAI_CHAT_DEPLOYMENT` (chat + tool calling, e.g. `gpt-4.1-mini`) and
   `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` (e.g. `text-embedding-3-small`, 1536 dims).
3. **Offline fallback.** When `AZURE_OPENAI_ENDPOINT` is empty the services use deterministic local
   implementations (hashed bag-of-words embeddings, extractive answers, keyword tool routing). Tests always run
   on the fallback or a fake transport; they never call Azure.
4. **Vectors live in PostgreSQL** (`pgvector`, `vector(1536)`, HNSW cosine index) — still one database engine
   (ADR-0004). Each chunk records the `embedding_model` that produced it; search only compares vectors from the
   current model, and stale chunks are re-embedded by `POST /knowledge/reindex` or at startup seeding.
   The local PostgreSQL image is `postgres:16.x-alpine` (16.16 since ADR-0012) + pgvector built from source (`infra/postgres/Dockerfile`).
5. **The agent never mutates other services.** Its tools are read-only calls made with the *caller's own JWT*
   (so every existing RBAC/ownership rule still applies). Anything that changes state (cancel, refund, dispute,
   contact-detail change) becomes an `AgentTask` for a human (AGENT/ADMIN) to approve in the admin portal.
6. **Guardrails** in both services: PII masking (Aadhaar, PAN, card numbers, phone, email) before text leaves the
   platform or is written to the audit log; prompt-injection heuristics on user input and on retrieved chunks;
   answers grounded in retrieved context only, with citations; every question/answer written to an audit table.
7. **Role-scoped knowledge.** Documents have `audience` `PUBLIC` (everyone) or `STAFF` (AGENT, ADMIN). Only ADMIN
   uploads/deletes documents.

## Consequences
- ➕ Swap models (or move to Claude/Bedrock later) by changing env vars / one client module per service.
- ➕ Works offline and in CI with no keys; the real model is only needed for good answers.
- ➖ Customer questions (masked) are sent to Azure OpenAI — acceptable for dummy data; real data needs a DPA and
  region review (resource is in `eastus`).
- ➖ Existing local Postgres volumes need the AI databases created once: `scripts/create-ai-databases.sh`.
