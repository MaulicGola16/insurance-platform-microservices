# claims-service — Tasks

## Phase 1 — Scaffold
- [ ] T-01 Create folder layout per plan; pinned `requirements.txt`; `Dockerfile` (non-root, slim, runs `alembic upgrade head` then uvicorn).
- [ ] T-02 `core/config.py` (all env vars) + `.env.example` with dummy values.
- [ ] T-03 Logging with correlationId middleware; error shape `{code,message,details,correlationId}`; exception handlers.
- [ ] T-04 `GET /health` (DB, RabbitMQ, storage writable); test.

## Phase 2 — Data
- [ ] T-05 SQLAlchemy models `claim`, `claim_document`, `outbox_event`; sequence `claim_number_seq`.
- [ ] T-06 Alembic initial revision with constraints and indexes from plan; test upgrade/downgrade on testcontainer.

## Phase 3 — Domain logic
- [ ] T-07 `state_machine.py` with allowed transitions (BR-5); exhaustive unit tests.
- [ ] T-08 `cover.py` remaining-cover calculation (BR-3, BR-6); unit tests incl. boundary equal-to-remaining.
- [ ] T-09 Claim number generator `CLM-<YYYY>-<6 digits>` (BR-4); test.
- [ ] T-10 `policy_client.py` with service token, timeout, retries, 503 mapping; respx tests.

## Phase 4 — Claims API (FR-CLM-1, FR-CLM-3, FR-CLM-4, FR-CLM-5)
- [ ] T-11 JWT/JWKS verification, `current_user`, `require_role`.
- [ ] T-12 `POST /claims` with BR-1, BR-2, BR-3, BR-10 (outbox ClaimFiled in same tx); tests for each error code.
- [ ] T-13 `GET /claims` + `GET /claims/{id}` with role-scoped queries (BR-9); tests CUSTOMER/AGENT/ADMIN/cross-customer.
- [ ] T-14 `PATCH /claims/{id}/status` ADMIN-only, BR-5, BR-6, optimistic locking, outbox ClaimStatusChanged; tests.

## Phase 5 — Documents (FR-CLM-2)
- [ ] T-15 `storage.py`: write under base path with UUID names, traversal guard (BR-8); tests.
- [ ] T-16 `POST /claims/{id}/documents`: streaming size cap, magic-byte check, count ≤ 5, state check (BR-7); tests incl. renamed executable → 415, 11 MB → 413.
- [ ] T-17 `GET /claims/{id}/documents/{docId}`: authz + streaming download with safe headers; tests.

## Phase 6 — Events
- [ ] T-18 Outbox relay (`SKIP LOCKED`, publisher confirms, `correlationId` header); integration test with RabbitMQ container.
- [ ] T-19 Verify published payloads validate against `asyncapi.yaml` schemas (contract test).

## Phase 7 — Quality & security
- [ ] T-20 Coverage ≥ 70%; `ruff check .` clean.
- [ ] T-21 `pip-audit`, Semgrep, Trivy image scan clean.
- [ ] T-22 Fill `services/claims-service/CLAUDE.md` (port, DB, endpoints, events, test command).
- [ ] T-23 Add `claims_db` + `claims_user` to `infra/db-init/` and a `documents` volume in docker-compose (coordinate with infra step).

## Multi-agent assessment (ADR-0013, BR-20)
- [ ] T-24 Pin langgraph / langchain-core / langchain-openai (same versions as agent-service); pip-audit + Trivy clean.
- [ ] T-25 Split `assessment.py`: `load_context` (existing rules + extraction) and a `single` engine that keeps today's
      behaviour; `ASSESSMENT_ENGINE` and `ASSESSMENT_NODE_TIMEOUT_SECONDS` in config and `.env.example`.
- [ ] T-26 `assessment_graph/`: `documents`, `coverage`, `consistency` specialists (Azure structured output; local
      deterministic versions), parallel fan-out, `decide`, `validate`, `persist`; per-node timeout → `FAILED`.
- [ ] T-27 Findings carry the optional `agent` field (already in `claims.yaml`); show it as a badge in the admin
      portal's assessment panel.
- [ ] T-28 Tests: acceptance criteria 9–17 on both engines, scripted models, no Azure calls; coverage ≥ 70%.

## Definition of Done
- [ ] Endpoints match `claims.yaml`; events match `asyncapi.yaml`.
- [ ] Acceptance criteria 1–8 in `spec.md` pass.
- [ ] `pytest --cov=app --cov-fail-under=70` green; lint and scanners clean (no Critical/High).
- [ ] Runs via `docker compose up`; core buy flow unaffected when claims-service is stopped.
