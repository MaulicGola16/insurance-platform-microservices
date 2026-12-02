# notification-service — Spec

## Purpose
Turn domain events into email/SMS messages for customers, keep an auditable log of every notification, and let users read their own notifications. Sending is **event-driven only**; the REST API exposes the log and admin operations.

## Scope
| Feature | FR |
|---|---|
| Email (+ SMS when phone exists) on policy purchased/issued/cancelled, payment succeeded/failed, refund processed, claim filed, claim status changed | FR-NOT-1 |
| Renewal reminders 30 / 7 / 1 days before expiry (from `PolicyRenewalDue`) | FR-NOT-2 |
| Notification log with delivery status; users list their own | FR-NOT-3 |
| Local delivery: email → MailHog, SMS → console | FR-NOT-4 |
| ADMIN: retry failed notification, view/edit templates | FR-NOT-3 (ops) |

## Business rules
- **BR-1** Each consumed event maps to exactly one template code (table below). One event → one EMAIL notification, plus one SMS notification if the recipient has a phone number.
- **BR-2** Idempotency: an event with an already-processed `eventId` creates no new notifications and is acked.
- **BR-3** Recipient is always the event's `customerId`. Email/phone are resolved from auth-service at send time (never accepted from the event producer's payload, which doesn't carry them).
- **BR-4** Delivery attempts: max 3 per notification, exponential backoff (2 s, 8 s, 32 s). After the 3rd failure → status `FAILED`, `lastError` stored.
- **BR-5** ADMIN can re-queue only `FAILED` notifications; retry resets `attempts` to 0.
- **BR-6** Templates render in a **sandboxed** Jinja2 environment; only event `data` fields plus `customerName` are available. Email bodies are HTML-autoescaped.
- **BR-7** Template updates must compile; invalid templates are rejected (`INVALID_TEMPLATE`) and the previous version stays active.
- **BR-8** For non-ADMIN callers, `to` is masked (`a***@example.com`, `+91******3210`). Users see only notifications where `userId = sub`. ADMIN may filter by any `userId`.
- **BR-9** Money in message bodies is formatted from paise as `₹1,234.56`; dates as `DD MMM YYYY` (IST display, UTC stored).
- **BR-10** A failure to send never blocks or retries the *business* flow — it only affects this service (NFR-2).

| Event (routing key) | Template |
|---|---|
| PolicyPurchased (`policy.purchased`) | `POLICY_PURCHASED` |
| PolicyIssued (`policy.issued`) | `POLICY_ISSUED` |
| PolicyCancelled (`policy.cancelled`) | `POLICY_CANCELLED` |
| PolicyRenewalDue (`policy.renewal_due`) | `RENEWAL_REMINDER` |
| PaymentSucceeded (`payment.succeeded`) | `PAYMENT_SUCCEEDED` |
| PaymentFailed (`payment.failed`) | `PAYMENT_FAILED` |
| RefundProcessed (`payment.refund_processed`) | `REFUND_PROCESSED` |
| ClaimFiled (`claim.filed`) | `CLAIM_FILED` |
| ClaimStatusChanged (`claim.status_changed`) | `CLAIM_STATUS_CHANGED` |

## API
Contract: [`specs/contracts/openapi/notification.yaml`](../../contracts/openapi/notification.yaml)

| Method | Path | Roles | Notes |
|---|---|---|---|
| GET | `/notifications` | CUSTOMER, AGENT (own); ADMIN (any, `userId` filter) | Filters: channel, status; paged |
| GET | `/notifications/{notificationId}` | owner, ADMIN | `to` masked for non-ADMIN |
| POST | `/notifications/{notificationId}/retry` | ADMIN | Only FAILED → 202 |
| GET | `/notifications/templates` | ADMIN | |
| PUT | `/notifications/templates/{code}` | ADMIN | Compile-checked |
| GET | `/health` | public | Mongo + RabbitMQ + SMTP checks |

## Events
- **Published:** none.
- **Consumed:** all 9 events in the table above (see `asyncapi.yaml`).

## Error cases
| Condition | HTTP | Code |
|---|---|---|
| Missing/invalid JWT | 401 | `UNAUTHENTICATED` |
| Non-ADMIN passes `userId` of another user / reads another's notification | 403 | `FORBIDDEN` |
| Notification not found | 404 | `NOT_FOUND` |
| Retry on non-FAILED notification | 409 | `INVALID_STATE` |
| Template does not compile / unknown variable used | 400 | `INVALID_TEMPLATE` |
| Non-ADMIN calls template or retry endpoints | 403 | `FORBIDDEN` |
| Event payload fails schema validation (worker) | – | message dead-lettered, logged `INVALID_EVENT` |
| Recipient lookup fails (auth-service down) | – | message nacked → retried → DLQ after 3 |

## Acceptance criteria
1. **Given** a `PolicyIssued` event for customer C with a phone, **when** the worker consumes it, **then** one EMAIL appears in MailHog, one SMS is logged to console, and two notifications with status `SENT` exist for C.
2. **Given** the same `PolicyIssued` event is delivered twice, **when** the worker consumes the duplicate, **then** no new notifications are created and the message is acked.
3. **Given** SMTP is down, **when** an email is attempted 3 times, **then** the notification is `FAILED` with `attempts = 3` and `lastError` set; the business flow is unaffected.
4. **Given** a FAILED notification, **when** ADMIN calls retry, **then** response is 202 and it is eventually `SENT` once SMTP is back.
5. **Given** customer A, **when** A calls `GET /notifications`, **then** only A's notifications are returned with masked `to`.
6. **Given** customer A, **when** A calls `GET /notifications?userId=<B>`, **then** 403.
7. **Given** ADMIN submits a template containing `{{ ''.__class__ }}`, **when** saving, **then** 400 `INVALID_TEMPLATE` and the old template remains.
8. **Given** a malformed `payment.succeeded` message, **when** consumed, **then** it lands in `notification.payment.succeeded.dlq`.

## Out of scope
Real email/SMS providers, push notifications, user notification preferences/unsubscribe, localisation, attachments (policy PDF is linked, not attached).
