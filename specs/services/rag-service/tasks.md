# rag-service — Tasks

## Phase 1 — Scaffold
- [x] T-01 Folder layout, pinned `requirements.txt` / `requirements-dev.txt`, Dockerfile (non-root, migrates then uvicorn on 8004), `.dockerignore` keeping seed docs.
- [x] T-02 `core/config.py` (+ Azure / RAG settings, per-mode min score) and `.env.example` with dummy values.
- [x] T-03 Logging with correlationId, error shape, handlers (413/415/422 codes).
- [x] T-04 `GET /health` with postgres check and LLM mode.

## Phase 2 — Data
- [x] T-05 Models `document`, `chunk` (Vector 1536), `rag_audit`.
- [x] T-06 Alembic 0001 incl. `CREATE EXTENSION vector`, CHECKs, HNSW index; upgrade/downgrade verified.

## Phase 3 — Pipeline
- [x] T-07 `ingestion.py`: magic-byte detection, pypdf extraction, normalisation, chunker; unit tests.
- [x] T-08 `guardrails.py`: PII masking (Aadhaar, PAN, Luhn cards, phone, email; UUID-safe) + injection heuristics; unit tests.
- [x] T-09 `llm.py`: Azure v1 client (api-key, deployments, dimensions, retries, 503), local embedder/answerer, factory; MockTransport tests.

## Phase 4 — API (FR-RAG-1..4)
- [x] T-10 JWT/JWKS + `require_user/staff/admin` (SERVICE refused).
- [x] T-11 Upload with size cap; list/get/delete; reindex; RBAC tests.
- [x] T-12 Search with audience/product/plan filters and current-model filter; STAFF-leak test.
- [x] T-13 Ask: masking, injection refusal, min score, poisoned-chunk drop, citations, audit; tests.
- [x] T-14 Responses validated against `knowledge.yaml` (openapi-core).

## Phase 5 — Content & ops
- [x] T-15 Six sample documents matching the seeded catalog; idempotent seed + stale re-embed; background seed on start.
- [x] T-16 Coverage ≥ 70 % (97 %), ruff, ruff format, mypy, pip-audit clean.
- [ ] T-17 OCR for scanned PDFs (v2).
- [ ] T-18 Live smoke test against the owner's Azure deployments (needs endpoint + key).
