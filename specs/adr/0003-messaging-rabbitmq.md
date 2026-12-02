# ADR-0003: RabbitMQ for asynchronous events

- **Status:** Accepted
- **Date:** 2026-12-01

## Context
Several flows cross service boundaries without needing an immediate answer: activate a policy after payment, send emails, refund after cancellation, notify on claim updates. Doing these synchronously would couple availability (e.g. notification downtime blocking purchases) and lengthen request latency.

## Decision
Use **RabbitMQ** (3.x, management plugin) as the message broker.

- One durable **topic exchange** `insurance.events`. Routing key = dotted event type (`policy.purchased`, `payment.succeeded`, …).
- Each consumer declares its own durable queue named `<service>.<routing-key>` using the short service name (e.g. `notification.payment.succeeded`, `policy.payment.succeeded`) bound to that routing key, with a **dead-letter exchange** `insurance.events.dlx` and queue `<queue>.dlq`. A service may add a delayed-retry queue `<queue>.retry` (message TTL, dead-letters back to the main queue) for backoff.
- **Envelope** for every message (JSON):
  `{ eventId (UUID), eventType, eventVersion, occurredAt, producer, correlationId, data: {...} }`.
- **Producers** use the transactional **outbox**: the event is written to an `outbox_event` table in the same DB transaction as the state change; a relay publishes with publisher confirms and marks it published.
- **Consumers** are idempotent: record `eventId` in a `processed_event` table/collection before acknowledging; manual ack; up to 3 retries with backoff, then dead-letter.
- **Versioning:** additive changes keep `eventVersion`; breaking changes publish a new version alongside the old until all consumers migrate.
- Contracts live in `specs/contracts/events/asyncapi.yaml`.

## Consequences
- ➕ Temporal decoupling; notification/claims outages don't affect buy/pay (NFR-2).
- ➕ Flexible routing and DLQs out of the box; light enough for docker-compose; good client libs in all three stacks (amqplib, aio-pika, Spring AMQP).
- ➖ At-least-once delivery → every consumer must dedupe.
- ➖ No long-term event log/replay like Kafka; acceptable since services don't event-source.

## Alternatives considered
- **Kafka:** better for high-throughput streams and replay, but heavier locally (ZooKeeper/KRaft, more RAM) and overkill for this event volume. Can be revisited if event sourcing or analytics streaming is needed.
- **Synchronous REST only:** simpler but couples availability and latency; rejected.
- **Redis Streams:** already in the stack, but weaker routing/DLQ tooling and less familiar to the team.
