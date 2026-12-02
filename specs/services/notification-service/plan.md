# notification-service — Plan

## Stack & libraries
Python 3.12 · FastAPI 0.115 · Uvicorn 0.32 · Pydantic 2.9 / pydantic-settings 2.6 · Motor 3.6 (async MongoDB) · aio-pika 9.4 (RabbitMQ) · Jinja2 3.1 (`SandboxedEnvironment`) · aiosmtplib 3.0 · httpx 0.27 · PyJWT[crypto] 2.9 (JWKS) · tenacity 9.0 · structlog 24.4.
Dev: pytest 8.3 · pytest-asyncio 0.24 · pytest-cov 5.0 · mongomock-motor 0.0.34 · testcontainers 4.8 (RabbitMQ/Mongo for integration) · ruff 0.7 · respx 0.21 (httpx mocks).

Two processes from one image:
- `api` → `uvicorn app.main:app --port 8002`
- `worker` → `python -m app.events.worker`

## Folder layout
```
services/notification-service/
├── CLAUDE.md
├── app/
│   ├── main.py                    # FastAPI app factory, routers, /health
│   ├── api/                       # notifications.py, templates.py, deps.py (auth, paging)
│   ├── core/                      # config.py, security.py (JWT/JWKS), logging.py, errors.py
│   ├── models/                    # Mongo document helpers (notification, template, processed_event)
│   ├── schemas/                   # Pydantic: API DTOs + event envelope/data models per event
│   ├── services/                  # notification_service.py, renderer.py, recipient_client.py,
│   │                              # channels/{email_smtp.py, sms_console.py}, masking.py, money.py
│   └── events/                    # worker.py, topology.py (exchanges/queues/DLQ), handlers.py
├── templates/seed/                # default template files loaded on first start
├── tests/{unit,integration}/
├── Dockerfile
└── requirements.txt
```

## Data design (MongoDB `notification_db`)
| Collection | Key fields | Indexes |
|---|---|---|
| `notifications` | see 03-domain-model §6 | `{userId:1, createdAt:-1}`, `{status:1, createdAt:1}`, unique `{sourceEventId:1, channel:1}` |
| `templates` | `code`, `channel`, `subject`, `bodyTemplate`, `updatedAt` | unique `{code:1, channel:1}` |
| `processed_events` | `_id = eventId`, `eventType`, `processedAt` | TTL on `processedAt` 30 days |

No migration tool; an idempotent `ensure_indexes()` + template seeding runs at startup. The unique `{sourceEventId, channel}` index is the second line of defence for BR-2.

## Key flows
**Event → notification (worker)**
1. Consume from `notification.<event>` queue (prefetch 10, manual ack).
2. Validate envelope + `data` with the Pydantic model for `eventType`; invalid → `reject(requeue=False)` → DLQ.
3. If `processed_events` has `eventId` → ack, stop (BR-2).
4. Resolve recipient (email, phone, fullName) for `data.customerId` via `RecipientClient` (cached 5 min).
5. Render template (BR-6, BR-9); insert notification(s) `QUEUED` + insert `processed_events` (same Mongo transaction on replica set; fallback: rely on unique index).
6. Ack the message. Hand notifications to the in-process sender.
7. Sender: send via channel adapter; on success `SENT` + `sentAt`; on error increment `attempts`, backoff per BR-4; after 3 → `FAILED`.

**Retry (ADMIN):** check status FAILED → set `QUEUED`, `attempts=0` → sender picks it up. A periodic sweeper (every 30 s) also sends `QUEUED` notifications older than 30 s (covers worker crashes).

**Recipient lookup failure:** republish to a wait queue `notification.<event>.retry` (per-message TTL 2 s / 8 s / 32 s, dead-letters back to the main queue) and ack the original; after 3 retries (tracked in an `x-retry-count` header) → publish to `.dlq` (ADR-0003: 3 retries with backoff, then dead-letter).

## Security implementation
- JWT verified against auth-service JWKS (`iss=insurance-auth`, `aud=insurance-platform`); role from `role` claim.
- Ownership: query always constrained by `userId = sub` unless role ADMIN (BR-8).
- Masking applied in the response serializer for non-ADMIN (BR-8); full addresses never logged.
- Jinja2 `SandboxedEnvironment(autoescape=True for EMAIL)`, `StrictUndefined`, allow-listed variables only (BR-6/7).
- Service token (client credentials from `/internal/token`) for auth-service calls; secret from env.
- No PII in logs: log `notificationId`, `template`, `userId`, never `to`/`body`.

## Integrations
| With | How | Purpose |
|---|---|---|
| RabbitMQ | aio-pika; exchange `insurance.events`; queues `notification.<event>` + `.dlq` via DLX `insurance.events.dlx` | Consume 9 events |
| auth-service | `POST /internal/token` (service token) + `GET /internal/users/{userId}` (SERVICE token) | Email/phone/name of `customerId` |
| MailHog | SMTP `mailhog:1025` | Local email |
| Console | structured log line `sms.sent` | Local SMS |

> Recipient lookup: `GET /internal/users/{userId}` is in `auth.yaml` and implemented in auth-service (returns id, email, phone, fullName, role, assignedAgentId, status). `RecipientClient` stays behind an interface so tests can stub it.

## Configuration
| Env var | Dummy example | Purpose |
|---|---|---|
| `PORT` | `8002` | API port |
| `MONGO_URI` | `mongodb://notification_user:changeme@mongo:27017/notification_db` | Datastore |
| `RABBITMQ_URL` | `amqp://guest:guest@rabbitmq:5672/` | Broker |
| `AUTH_JWKS_URL` | `http://auth-service:3001/.well-known/jwks.json` | JWT verification |
| `AUTH_BASE_URL` | `http://auth-service:3001` | Service token + recipient lookup |
| `SERVICE_CLIENT_ID` | `notification-service` | Client credentials |
| `SERVICE_CLIENT_SECRET` | `changeme-local-only` | Client credentials |
| `SMTP_HOST` / `SMTP_PORT` | `mailhog` / `1025` | Email |
| `MAIL_FROM` | `no-reply@insurance.local` | Sender |
| `SMS_ADAPTER` | `console` | SMS channel |
| `MAX_SEND_ATTEMPTS` | `3` | BR-4 |
| `LOG_LEVEL` | `INFO` | Logging |

## Testing strategy
- **Unit (bulk):** event→template mapping (BR-1), idempotency (BR-2), backoff/attempts (BR-4), retry state check (BR-5), sandbox rejects attribute access (BR-6/7), masking (BR-8), money/date formatting (BR-9), authz on every endpoint.
- **Integration:** testcontainers Mongo + RabbitMQ: publish each event → notification `SENT` with a fake SMTP; duplicate delivery; malformed → DLQ.
- **API:** FastAPI `TestClient` with locally generated RSA keypair + JWKS stub.
- Gate: `pytest --cov=app --cov-fail-under=70`; `ruff check .`.

## Observability
structlog JSON with `correlationId` (from event header / `X-Correlation-Id`), `eventId`, `notificationId`. `/health` checks Mongo ping, RabbitMQ connection, SMTP connect. Counters logged: sent / failed / dead-lettered per template.
