# claims-service — Plan

## Stack & libraries
Python 3.12 · FastAPI 0.115 · Uvicorn 0.32 · Pydantic 2.9 / pydantic-settings 2.6 · SQLAlchemy 2.0 (async) · asyncpg 0.30 · Alembic 1.13 · python-multipart 0.0.12 · filetype 1.2 (magic-byte detection) · aiofiles 24.1 · httpx 0.27 · tenacity 9.0 · aio-pika 9.4 (outbox relay) · PyJWT[crypto] 2.9 · structlog 24.4.
Dev: pytest 8.3 · pytest-asyncio 0.24 · pytest-cov 5.0 · respx 0.21 · testcontainers 4.8 (PostgreSQL, RabbitMQ) · ruff 0.7.

## Folder layout
```
services/claims-service/
├── CLAUDE.md
├── app/
│   ├── main.py                    # app factory, routers, /health, outbox relay startup
│   ├── api/                       # claims.py, documents.py, deps.py
│   ├── core/                      # config.py, security.py, logging.py, errors.py, db.py
│   ├── models/                    # SQLAlchemy: claim.py, claim_document.py, outbox_event.py
│   ├── schemas/                   # Pydantic DTOs; event payloads (ClaimFiled, ClaimStatusChanged)
│   ├── services/                  # claim_service.py, state_machine.py, cover.py,
│   │                              # document_service.py, storage.py, policy_client.py
│   └── events/                    # outbox.py (write helper), relay.py (publisher loop)
├── alembic/ + alembic.ini
├── tests/{unit,integration}/
├── Dockerfile
└── requirements.txt
```

## Data design (PostgreSQL `claims_db`)
| Table | Columns (key) | Indexes / constraints |
|---|---|---|
| `claim` | id uuid PK, claim_number text UNIQUE, policy_id, customer_id, agent_id (nullable, snapshot from policy), incident_date, claimed_amount bigint, approved_amount bigint NULL, currency, description, status, decision_reason, decided_by, decided_at, created_at, updated_at, version int | idx (customer_id, created_at desc), idx (agent_id), idx (policy_id, status); CHECK amounts > 0; CHECK status in (...) |
| `claim_document` | id uuid PK, claim_id FK, file_name, content_type, size_bytes, storage_path, uploaded_at | idx (claim_id); CHECK size_bytes ≤ 10485760 |
| `outbox_event` | id uuid PK (= eventId), aggregate_id, type, payload jsonb, created_at, published_at NULL | partial idx where published_at IS NULL |
| sequence `claim_number_seq` | | BR-4 |

Migrations: Alembic, one revision per change; `alembic upgrade head` on container start. Optimistic locking via `version` on `claim` (concurrent ADMIN decisions → 409).

## Key flows
**File claim**
1. Validate body (Pydantic). 2. `PolicyClient.get(policyId)` → `GET /internal/policies/{id}` with service token (2 s timeout, 2 retries; 503 on failure). 3. Check owner (BR-1), ACTIVE (BR-1), period (BR-2). 4. Compute remaining cover from own `claim` rows (BR-3). 5. In one transaction: insert claim (`SUBMITTED`, number from sequence, `agent_id` from policy) + `outbox_event` ClaimFiled. 6. Return 201.

**Upload document**
1. Load claim; owner + state check (BR-7). 2. Count docs < 5. 3. Stream upload to temp file, abort > 10 MB. 4. Detect type from first bytes (`filetype`). 5. Move to `${DOCUMENT_STORAGE_PATH}/claims/<claimId>/<uuid>.<ext>`; insert row. 6. On any failure delete temp file.

**Change status (ADMIN)**
1. `state_machine.transition(current, target)` (BR-5). 2. For APPROVED: validate amount vs remaining cover (BR-6, BR-3) — recompute inside the transaction with `SELECT ... FOR UPDATE` on the policy's claims. 3. Update claim + outbox `ClaimStatusChanged` in one transaction.

**Outbox relay**: background task every 1 s: select unpublished rows (`FOR UPDATE SKIP LOCKED`, batch 50) → publish to `insurance.events` with publisher confirms, routing key from type, `correlationId` header → set `published_at`.

## Security implementation
- JWT via JWKS (`iss`, `aud`, `exp`); `require_role("ADMIN")` on status endpoint.
- Visibility filter (BR-9): CUSTOMER `customer_id = sub`; AGENT `agent_id = sub`; ADMIN none. Applied in the repository, not just the router.
- Uploads: size cap enforced while streaming; magic-byte check; server-generated names; storage path resolved and verified to stay under the base directory (no path traversal); download sets `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.
- Parameterised SQL only (SQLAlchemy); no PII/description text in logs.
- Service token for policy-service from auth `/internal/token`.

## Integrations
| With | How | Purpose |
|---|---|---|
| policy-service | `GET /internal/policies/{id}` (SERVICE token), httpx + tenacity | Owner, status, period, sumInsured, agentId |
| auth-service | `POST /internal/token`, JWKS | Service token, JWT verification |
| RabbitMQ | outbox relay → `insurance.events` | `claim.filed`, `claim.status_changed` |
| Local volume | `/data/claim-documents` (own docker volume `claims-docs`) | Document storage |

## Multi-agent assessment (ADR-0013, BR-20)
`app/services/assessment_graph/` (LangGraph; langchain-openai `ChatOpenAI` on the Azure v1 endpoint, image inputs as
LangChain content blocks):
```
state.py        AssessmentState: context (rule checks, policy, doc texts/images, wording chunks, history),
                findings_by_agent, red_flags, verdict, errors
context.py      load_context — today's deterministic rule checks and extraction, moved out of assessment.py
specialists.py  documents / coverage / consistency: each a structured-output call with its own JSON schema and
                prompt; local deterministic versions for the offline fallback
decide.py       merges findings → the existing v2 assessment schema (strict); local version = today's rule-based assessor
build.py        StateGraph: load_context → (documents, coverage, consistency in parallel) → decide → validate → persist
```
- No checkpointer: one assessment runs start to finish inside the existing background task; a restart leaves it
  `PENDING` and the 10-minute rule (ADR-0007 §7) makes it `FAILED`.
- `validate` reuses the current BR-13/17/18 code path, so both engines share one validator.
- Each node runs under `asyncio.timeout(ASSESSMENT_NODE_TIMEOUT_SECONDS)`; any exception → `FAILED`.
- Untrusted text goes to every specialist through `scan_untrusted` (ADR-0009), fenced as data.

## Configuration
| Env var | Dummy example | Purpose |
|---|---|---|
| `PORT` | `8003` | API port |
| `DATABASE_URL` | `postgresql+asyncpg://claims_user:changeme@postgres:5432/claims_db` | Datastore |
| `RABBITMQ_URL` | `amqp://guest:guest@rabbitmq:5672/` | Outbox relay |
| `AUTH_JWKS_URL` | `http://auth-service:3001/.well-known/jwks.json` | JWT verification |
| `AUTH_BASE_URL` | `http://auth-service:3001` | Service token |
| `POLICY_SERVICE_URL` | `http://policy-service:8081` | Policy lookup |
| `SERVICE_CLIENT_ID` | `claims-service` | Client credentials |
| `SERVICE_CLIENT_SECRET` | `changeme-local-only` | Client credentials |
| `DOCUMENT_STORAGE_PATH` | `/data/claim-documents` | Upload root |
| `MAX_UPLOAD_BYTES` | `10485760` | BR-7 |
| `MAX_DOCUMENTS_PER_CLAIM` | `5` | BR-7 |
| `LOG_LEVEL` | `INFO` | Logging |

## Testing strategy
- **Unit:** state machine (all valid + invalid transitions, BR-5), remaining-cover maths (BR-3/6), period check (BR-2), claim number format (BR-4), magic-byte detection with real sample bytes incl. renamed executable (BR-7), path-traversal guard (BR-8), visibility filters per role (BR-9).
- **Integration:** testcontainers Postgres: file → approve → paid; concurrent approvals → one 409; outbox row written in same tx and relayed to RabbitMQ container. respx stubs policy-service.
- **API:** TestClient with locally generated JWTs for CUSTOMER/AGENT/ADMIN.
- Gate: `pytest --cov=app --cov-fail-under=70`; `ruff check .`.

## Observability
structlog JSON with `correlationId`, `claimId`, `claimNumber`. `/health` checks DB, RabbitMQ, storage path writable. Log outbox lag (oldest unpublished age) every minute; warn if > 60 s.
