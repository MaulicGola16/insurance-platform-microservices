# rag-service — Plan

## Stack & libraries
| Concern | Choice |
|---|---|
| Runtime / web | Python 3.14, FastAPI 0.163, Uvicorn (`app.main:app_from_env --factory`) — same pins as quote-service |
| DB | PostgreSQL 16 + pgvector (`pgvector==0.5.1` SQLAlchemy type), SQLAlchemy 2.1 async + asyncpg, Alembic |
| Files | `pypdf==7.2.0` (text layer only), `python-multipart==0.0.34` (uploads) |
| LLM | `httpx` → Azure OpenAI v1 API (`/openai/v1/embeddings`, `/openai/v1/chat/completions`, header `api-key`); 3 attempts on 408/429/5xx/network with 0.5 s/1 s backoff; other 4xx fail fast; all → 503 |
| Fallback | `LocalEmbedder` (blake2b-hashed unigrams + bigrams, signed, sublinear tf, L2-normalised, 1536 dims) and `LocalAnswerer` (top-3 overlapping sentences with `[n]`) |
| Tests | pytest + real Postgres/pgvector (`initdb` cluster or `TEST_DATABASE_URL`), `httpx.MockTransport` for Azure, openapi-core validation against `knowledge.yaml` |

## Layout
```
services/rag-service/
├── app/main.py                 # factory: engine, http, verifier, models, KnowledgeService; seeds in background when SEED_ON_START
├── app/api/                    # knowledge.py (thin), health.py
├── app/core/                   # config, errors, logging, security (require_user/staff/admin)
├── app/models/knowledge.py     # Document, Chunk(Vector(1536)), RagAudit
├── app/schemas/knowledge.py    # camelCase Pydantic models
├── app/services/               # ingestion.py (pure), guardrails.py (pure), llm.py, knowledge_service.py
├── app/seed.py + seed_docs/    # 6 sample Markdown documents
└── alembic/versions/0001_create_knowledge.py
```

## Data design
- `document` (uuid PK, title, doc_type CHECK, audience CHECK, product_type CHECK/NULL, plan_id NULL, source_filename, chunk_count, embedding_model, created_by, created_at).
- `chunk` (uuid PK, document_id FK ON DELETE CASCADE, ordinal UNIQUE per document, content, audience/product_type/plan_id copied from the document for filtering, `embedding vector(1536)`, embedding_model, created_at). Index: HNSW `vector_cosine_ops`; btree on document_id, embedding_model. Queries `SET LOCAL hnsw.ef_search = 200` so filtered scans still fill top-k.
- `rag_audit` (uuid PK, user_id, role, question_masked, answer, sources JSONB, model, flagged, created_at).

## Model switching
Changing the embedding deployment (or adding an Azure endpoint) leaves old chunks invisible to search until re-embedded: `POST /knowledge/reindex` (ADMIN) or the seed step on start.

## Local testing as root (containers)
`initdb` refuses root; start a cluster as `postgres`, create a database, `DATABASE_URL=… python -m alembic upgrade head`, then `TEST_DATABASE_URL=… pytest`.
