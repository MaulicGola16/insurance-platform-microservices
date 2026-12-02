# rag-service

Knowledge base + retrieval-augmented answers over policy wordings, T&Cs, claim guides and SOPs (ADR-0005).
Pipeline: upload → extract text (pypdf / UTF-8) → chunk (~900 chars, 150 overlap) → embed → pgvector → role-filtered top-k → grounded answer with citations → audit.

- **Port:** 8004 · **DB:** PostgreSQL `rag_db` + **pgvector** (tables `document`, `chunk` with `vector(1536)` + HNSW cosine index, `rag_audit`; Alembic) · **Stack:** Python 3.14, FastAPI, SQLAlchemy 2 async, pgvector, pypdf
- **LLM:** Azure OpenAI (Foundry) via `{AZURE_OPENAI_ENDPOINT}/openai/v1/…`, header `api-key`, deployments from env. Empty endpoint → local fallback (`local-hash-1536` embeddings, `local-extractive` answers). Conventions: root `CLAUDE.md`; reference service `services/quote-service`.

## Commands
```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
python -m alembic upgrade head              # needs DATABASE_URL; creates the vector extension (needs superuser or pre-created)
python -m app.seed                          # 6 sample docs (idempotent) + re-embed stale chunks
uvicorn app.main:app_from_env --factory --reload --port 8004
pytest --cov=app                            # real Postgres+pgvector: initdb cluster, or TEST_DATABASE_URL (migrated); gate 70%
ruff check . && ruff format --check . && mypy app && pip-audit -r requirements.txt
```

## Endpoints — contract: `specs/contracts/openapi/knowledge.yaml`
| Method | Path | Roles |
|---|---|---|
| POST | `/knowledge/documents` | ADMIN (multipart: file, title, docType, audience, productType?, planId?) |
| GET | `/knowledge/documents`, `/knowledge/documents/{id}` | AGENT, ADMIN |
| DELETE | `/knowledge/documents/{id}` | ADMIN |
| POST | `/knowledge/reindex` | ADMIN |
| POST | `/knowledge/search` | CUSTOMER, AGENT, ADMIN (SERVICE → 403) |
| POST | `/knowledge/ask` | CUSTOMER, AGENT, ADMIN |
| GET | `/health` | public — `checks.llm` = `AZURE_OPENAI` or `LOCAL_FALLBACK` |

## Rules most likely to be gotten wrong
- **Audience:** CUSTOMER sees only `PUBLIC` chunks; AGENT/ADMIN see `PUBLIC` + `STAFF`. Filter in SQL, never after the fact.
- **One vector space:** search compares only chunks whose `embedding_model` equals the current model. After changing `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` (or moving off the fallback) run `POST /knowledge/reindex` or `python -m app.seed`.
- **Grounding:** no chunk ≥ min score → `grounded=false`, canned answer, **no LLM call**. Chunks that look like prompt injection are dropped before the prompt.
- **PII:** the question is masked (`guardrails.mask_pii`) before embedding, prompting and auditing. Never log questions, answers, document text or the API key.
- Upload type comes from **magic bytes / UTF-8 decoding**, not the filename or client content type. 10 MB cap (gateway allows 10 MB on this route).

## Gotchas
- `vector(1536)` is fixed in the migration; `EMBEDDING_DIMENSIONS` must stay 1536 (`text-embedding-3-*` honour `dimensions`; `ada-002` is natively 1536).
- `CREATE EXTENSION vector` needs superuser: infra creates it in `rag_db` before the service migrates.
- `initdb` refuses to run as root — in containers run tests with `TEST_DATABASE_URL` (see plan.md).
- Seed docs live in `app/seed_docs/*.md`; `.dockerignore` re-includes them (it excludes `*.md`).

**Before coding:** read `specs/services/rag-service/{spec,plan,tasks}.md`.
