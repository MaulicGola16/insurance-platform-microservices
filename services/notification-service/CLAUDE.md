# notification-service

Turns domain events into email/SMS, keeps an auditable notification log, exposes it via a read API plus admin retry/template ops. Sending is **event-driven only**.

**Port** 8002 · **DB** MongoDB `notification_db` · **Stack** Python 3.12, FastAPI 0.115, Motor 3.6, aio-pika 9.4, Jinja2 (sandboxed), aiosmtplib

Two processes, one image:
- API: `uvicorn app.main:app --port 8002`
- Worker: `python -m app.events.worker`

Before coding: read `specs/services/notification-service/{spec,plan,tasks}.md`, `specs/contracts/openapi/notification.yaml`, `asyncapi.yaml`. Conventions: root `CLAUDE.md`. Patterns: `.claude/skills/notification-service/SKILL.md`.

## Commands
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8002      # API
python -m app.events.worker                    # consumer worker
pytest --cov=app --cov-fail-under=70           # tests + gate
ruff check .                                   # lint
```

## Endpoints ([notification.yaml](../../specs/contracts/openapi/notification.yaml))
| Method | Path | Roles |
|---|---|---|
| GET | `/notifications` | CUSTOMER/AGENT own · ADMIN any (`userId` filter) |
| GET | `/notifications/{id}` | owner, ADMIN |
| POST | `/notifications/{id}/retry` | ADMIN (FAILED only → 202) |
| GET | `/notifications/templates` | ADMIN |
| PUT | `/notifications/templates/{code}` | ADMIN |
| GET | `/health` | public (Mongo, RabbitMQ, SMTP) |

Route order matters: register `/notifications/templates` **before** `/notifications/{notificationId}`.

## Events
- **Publishes:** none.
- **Consumes (9):** `policy.purchased|issued|cancelled|renewal_due`, `payment.succeeded|failed|refund_processed`, `claim.filed|status_changed` → template codes in spec BR-1 table. Queues per plan: `notification.<routing key>` + `.retry` + `.dlq`.

## Sync dependencies
- auth-service `GET /internal/users/{userId}` (SERVICE token) → email, phone, fullName; cached 5 min. Token from `POST /internal/token`.
- MailHog SMTP `mailhog:1025`; SMS → console log line `sms.sent`.

## Rules most likely to be gotten wrong
- **BR-1** One event → one EMAIL + one SMS only if recipient has a phone.
- **BR-2** Already-processed `eventId` → ack, create nothing (`processed_events` + unique `{sourceEventId, channel}` index).
- **BR-3** Recipient = event `customerId`; contact data **only** from auth-service.
- **BR-4** Max 3 send attempts, backoff 2 s / 8 s / 32 s, then `FAILED` with `lastError`.
- **BR-6/7** `SandboxedEnvironment`, `StrictUndefined`, autoescape for EMAIL; only event `data` + `customerName` in context; invalid template → 400 `INVALID_TEMPLATE`, old version kept.
- **BR-8** Non-ADMIN: `to` masked; query always constrained to `userId = sub`; non-ADMIN `userId` filter for someone else → 403.
- **BR-9** Money from paise as `₹1,234.56`; dates `DD MMM YYYY` in IST.
- **BR-10** Never call back into business services or block their flow.

## Gotchas
- Invalid envelope/data → `reject(requeue=False)` → DLQ, logged `INVALID_EVENT`. Recipient lookup failure → `.retry` wait queue (TTL 2/8/32 s, `x-retry-count`), DLQ after 3.
- Ack only after notification rows + processed marker are written.
- Never log `to` or `body`; log `notificationId`, `template`, `userId`.
- `ensure_indexes()` + template seeding run at startup (no migration tool).
- plan.md's "contract gap" note is resolved: `GET /internal/users/{userId}` now exists in `auth.yaml`.
