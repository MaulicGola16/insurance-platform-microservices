# policy-service — Tasks (Python, ADR-0004)

## Setup
- [x] T-01 Python template folders, pinned `requirements*.txt`, ruff/mypy/pytest config (pyproject).
- [x] T-02 `core/config.py` (pydantic-settings) + `.env.example` with dummy values.
- [x] T-03 App factory with injectable deps; correlation-id + JSON logging; uniform error handler.

## Data
- [x] T-04 SQLAlchemy models + Alembic 0001 (policies, sequence, partial unique renewal index, outbox, processed_event, renewal_reminder, policy_refund).

## Core logic
- [x] T-05 `rules.py`: state machine (BR-5), dates (BR-6), policy number (BR-7), pro-rata (BR-11), renewal window (BR-10).
- [x] T-06 Purchase from consumed quote incl. AGENT assignment, ADMIN block, LIFE nominee pre-check (BR-1..BR-4).
- [x] T-07 Activation on PaymentSucceeded with dedupe, row lock, BR-8 checks, PolicyIssued, PDF after commit.
- [x] T-08 PaymentFailed ×3 → cancel; RefundProcessed recorded.
- [x] T-09 Renewal (window, plan check before consume, one live renewal) and cancellation (owner/ADMIN, refund).
- [x] T-10 Schedulers: unpaid timeout, reminders 30/7/1 once, expiry after grace, missing-PDF retry.

## API & security
- [x] T-11 All routes in `policy.yaml`; `/internal/policies/{id}` SERVICE only.
- [x] T-12 JWT via JWKS; visibility per BR-13 + constitution rule 6 (other customer → 404).

## Events
- [x] T-13 Outbox writer + relay (SKIP LOCKED, mark after send); aio-pika publisher; consumers on `policy.payment.*` with DLQ and 3 attempts.

## Tests
- [x] T-14 Unit tests for rules (table-driven).
- [x] T-15 Integration on real PostgreSQL for AC1–AC8 + error table; responses validated against `policy.yaml`.
- [x] T-16 Relay success/failure, duplicate delivery, concurrent activation (one number).
- [x] T-17 Coverage ≥ 70% (91%); ruff, mypy, pip-audit clean.
- [ ] T-18 Test against a real RabbitMQ broker — open (handlers/relay are covered via `RecordingPublisher`; broker path verified in compose).

## Dummy data, Docker, docs
- [x] T-19 `python -m app.seed` / `SEED_ON_START`: 3 demo policies (ACTIVE, PENDING_PAYMENT, CANCELLED).
- [x] T-20 Dockerfile (python:3.14.7-slim, non-root, alembic + uvicorn, writable `/data/policy-documents`).
- [ ] T-21 Run in docker compose behind the gateway — pending compose integration.
- [x] T-22 CLAUDE.md, plan.md, SKILL.md updated for Python.

## Definition of Done
- [x] All endpoints in `policy.yaml` implemented; responses validated against the contract
- [x] Acceptance criteria 1–8 pass
- [x] Coverage ≥ 70%, ruff + mypy clean, pip-audit clean
- [ ] Container healthy in docker compose; buy → pay → ACTIVE via the gateway
