# claims-service (optional)

File claims against ACTIVE policies, upload documents, track status; ADMIN reviews, approves/rejects, marks paid. The buy-a-policy flow must never depend on this service.

**Port** 8003 · **DB** PostgreSQL `claims_db` (Alembic) · **Stack** Python 3.12, FastAPI 0.115, SQLAlchemy 2.0 async + asyncpg, aio-pika (outbox relay), `filetype` (magic bytes)

Before coding: read `specs/services/claims-service/{spec,plan,tasks}.md`, `specs/contracts/openapi/claims.yaml`, `asyncapi.yaml`. Conventions: root `CLAUDE.md`. No dedicated skill — follow the Python patterns in `.claude/skills/notification-service/SKILL.md` (config, JWT, errors, tests) and the outbox pattern in `.claude/skills/policy-service/SKILL.md`.

## Commands
```bash
pip install -r requirements.txt
alembic upgrade head                           # migrations
uvicorn app.main:app --reload --port 8003      # API (+ outbox relay background task)
pytest --cov=app --cov-fail-under=70           # tests + gate
ruff check .                                   # lint
```

## Endpoints ([claims.yaml](../../specs/contracts/openapi/claims.yaml))
| Method | Path | Roles |
|---|---|---|
| POST | `/claims` | CUSTOMER — policy owner |
| GET | `/claims` | CUSTOMER own · AGENT `agent_id = sub` · ADMIN all |
| GET | `/claims/{id}` | owner, assigned AGENT, ADMIN |
| POST | `/claims/{id}/documents` (multipart) | owner |
| GET | `/claims/{id}/documents/{docId}` | owner, assigned AGENT, ADMIN |
| PATCH | `/claims/{id}/status` | ADMIN |
| GET | `/health` | public (DB, RabbitMQ, storage writable) |

## Events
- **Publishes (outbox, same TX):** `claim.filed` on create; `claim.status_changed` on every transition.
- **Consumes:** none.

## Sync dependencies
- policy-service `GET /internal/policies/{id}` (SERVICE token; 2 s timeout, 2 retries, 503 `DEPENDENCY_UNAVAILABLE`)
- auth-service `POST /internal/token`, JWKS

## Rules most likely to be gotten wrong
- **BR-1** Only the policy owner files; policy must be ACTIVE (`POLICY_NOT_ACTIVE`).
- **BR-2** `incidentDate ∈ [startDate, endDate]` and not in the future. Grace period (ACTIVE after `endDate`) is **not** cover.
- **BR-3** Remaining cover = `sumInsured − Σ approvedAmount` of this policy's APPROVED/PAID claims.
- **BR-4** `CLM-<YYYY>-<NNNNNN>` from DB sequence `claim_number_seq`.
- **BR-5** Only `SUBMITTED→UNDER_REVIEW→APPROVED|REJECTED`, `APPROVED→PAID`; else 409 `INVALID_STATE`.
- **BR-6** APPROVED needs `approvedAmount` (≤ min(claimed, remaining)) + `reason`; REJECTED needs `reason`; else 422 `DECISION_INCOMPLETE`. Recompute remaining cover inside the TX with `SELECT … FOR UPDATE`.
- **BR-7** Type by **magic bytes** ∈ {pdf, jpeg, png} (415 `UNSUPPORTED_MEDIA_TYPE`); ≤ 10 MB enforced while streaming (413 `FILE_TOO_LARGE`); ≤ 5 docs; only while SUBMITTED/UNDER_REVIEW (`CLAIM_CLOSED`).
- **BR-8** Stored names are server-generated UUIDs; resolved path must stay under the storage root.

## Gotchas
- Visibility filter applied in the repository layer, not just the router.
- `agent_id` is snapshotted from the policy at filing (agent of record).
- Optimistic `version` on `claim`: concurrent ADMIN decisions → 409.
- Downloads: `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, stored content type.
- Storage: own volume `/data/claim-documents` per 02-architecture §8 (plan.md's `DOCUMENT_STORAGE_PATH` example `/data/documents` is outdated).
- Never log claim descriptions or file contents.
