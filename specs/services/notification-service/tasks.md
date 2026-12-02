# notification-service — Tasks

## Phase 0 — Prerequisites
- [x] T-01 (done in auth-service) Add `GET /internal/users/{userId}` (SERVICE token → id, email, phone, fullName) to `contracts/openapi/auth.yaml` and the auth-service spec (BR-3). Blocks T-14.

## Phase 1 — Scaffold
- [ ] T-02 Create folder layout per plan; `requirements.txt` pinned; `Dockerfile` (non-root user, slim base, two entrypoints `api`/`worker`).
- [ ] T-03 `core/config.py` with pydantic-settings for all env vars; `.env.example` with dummy values.
- [ ] T-04 `core/logging.py` structlog JSON + correlationId middleware; `core/errors.py` error shape `{code,message,details,correlationId}`.
- [ ] T-05 `GET /health` checking Mongo, RabbitMQ, SMTP; test.

## Phase 2 — Data
- [ ] T-06 `ensure_indexes()` for `notifications`, `templates`, `processed_events` (incl. unique `{sourceEventId,channel}`, TTL); test it is idempotent.
- [ ] T-07 Seed default templates for all 9 codes × EMAIL/SMS from `templates/seed/`.

## Phase 3 — Rendering & channels
- [ ] T-08 `renderer.py` with `SandboxedEnvironment`, `StrictUndefined`, autoescape for EMAIL (BR-6); unit tests incl. sandbox escape attempt.
- [ ] T-09 `money.py` / date formatting helpers (BR-9) with tests (`1234567` paise → `₹12,345.67`).
- [ ] T-10 `channels/email_smtp.py` (aiosmtplib) and `channels/sms_console.py` behind a `Channel` protocol.
- [ ] T-11 Sender with attempts + exponential backoff, `FAILED` after 3 (BR-4); unit tests with failing fake channel.

## Phase 4 — Event consumption (FR-NOT-1, FR-NOT-2)
- [ ] T-12 Pydantic models for the envelope and all 9 event `data` payloads (match `asyncapi.yaml`).
- [ ] T-13 `events/topology.py`: declare `insurance.events`, DLX `insurance.events.dlx`, queues `notification.<event>` + `.dlq`, bindings.
- [ ] T-14 `recipient_client.py`: service token from `/internal/token`, user lookup, 5-min cache; respx tests.
- [ ] T-15 `handlers.py`: event→template map (BR-1), idempotency via `processed_events` (BR-2), create EMAIL + optional SMS notifications.
- [ ] T-16 `worker.py`: consume with manual ack, invalid → DLQ, lookup failure → retry then DLQ.
- [ ] T-17 Sweeper for stale `QUEUED` notifications.
- [ ] T-18 Integration test (testcontainers): publish each event type → notification `SENT`; duplicate eventId → no new rows; malformed → DLQ.

## Phase 5 — REST API (FR-NOT-3)
- [ ] T-19 `core/security.py`: JWT verification via JWKS, `current_user` dependency, `require_role`.
- [ ] T-20 `GET /notifications` with ownership filter, ADMIN `userId` filter, paging (BR-8); tests for CUSTOMER, AGENT, ADMIN, cross-user 403.
- [ ] T-21 `GET /notifications/{id}` with masking for non-ADMIN (BR-8); tests.
- [ ] T-22 `POST /notifications/{id}/retry` ADMIN-only, 409 if not FAILED (BR-5); tests.
- [ ] T-23 `GET /notifications/templates`, `PUT /notifications/templates/{code}` with compile check (BR-7); tests.
- [ ] T-24 Register routes so `/notifications/templates` is matched before `/notifications/{notificationId}`; test.

## Phase 6 — Quality & security
- [ ] T-25 Coverage ≥ 70%, `ruff check .` clean.
- [ ] T-26 `pip-audit` clean; Semgrep clean; no PII in logs (grep test on captured logs).
- [ ] T-27 `services/notification-service/CLAUDE.md` filled (port, DB, endpoints, events, test command).

## Definition of Done
- [ ] All endpoints match `notification.yaml`; all consumed events match `asyncapi.yaml`.
- [ ] Acceptance criteria 1–8 in `spec.md` pass (automated where possible; MailHog check manual).
- [ ] `pytest --cov=app --cov-fail-under=70` green; lint clean; scanners show no Critical/High.
- [ ] Runs via `docker compose up` as `notification-api` + `notification-worker`.
