# ADR-0002: Database per service

- **Status:** Accepted — datastore table superseded by ADR-0004 (PostgreSQL only; MongoDB removed)
- **Date:** 2026-12-01

## Context
Services must evolve and deploy independently. A shared database would couple schemas, let services bypass each other's business rules, and make ownership of data unclear.

## Decision
Each service owns its datastore exclusively. No other service may connect to it.

| Service | Store | Why |
|---|---|---|
| auth-service | PostgreSQL `auth_db` | Relational users/tokens, unique constraints |
| catalog-service | MongoDB `catalog_db` | Products with nested plans, coverage lists, rules — document-shaped, read-heavy |
| quote-service | Redis + PostgreSQL `quote_db` | Redis for short-lived quotes (TTL 30 min); PG for saved quotes (30 days) |
| policy-service | PostgreSQL `policy_db` | System of record; transactions, state machine, outbox |
| payment-service | PostgreSQL `payment_db` | Money; ACID, unique idempotency keys, outbox |
| notification-service | MongoDB `notification_db` | Append-heavy notification log, flexible template payloads |
| claims-service | PostgreSQL `claims_db` | Workflow with relational documents, outbox |
| api-gateway | Redis (logical DB 1, key prefix `gw:rl:`) | Rate-limit counters only; no business data |

Quote-service uses Redis logical DB 0. File storage follows the same rule: one volume per service (policy documents, claim uploads), never shared.

Locally one PostgreSQL server and one MongoDB server host all databases, but **each service gets its own database and its own credentials** with no grants on other databases (created by `infra/db-init/`). Schema migrations live inside the owning service (Prisma/TypeORM migrations for Node, Alembic for Python, Flyway for Java).

## Consequences
- ➕ Clear ownership; schema changes are local; services can pick the best store.
- ➖ No cross-service joins. Data needed from another service is obtained by (a) a REST call to its API, or (b) a local read-model built from events, or (c) a snapshot copied at a business moment (e.g. policy snapshots plan name and premium at purchase).
- ➖ No distributed transactions. Consistency across services is eventual, using the transactional outbox and idempotent consumers (ADR-0003).
- Reporting across services (admin dashboards) is composed at the API/frontend level in v1.

## Alternatives considered
- **Shared database, schema per service:** cheaper locally but tempts cross-schema queries; rejected.
- **Single store type (all PostgreSQL):** viable, but MongoDB is a natural fit for the catalog and the training goal includes multiple stores.
