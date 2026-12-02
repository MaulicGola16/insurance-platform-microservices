# ADR-0001: Microservices with polyglot languages

- **Status:** Accepted — language table superseded by ADR-0004 (Python + FastAPI everywhere)
- **Date:** 2026-12-01

## Context
The platform covers distinct business capabilities (identity, catalog, pricing, policy administration, payments, notifications, claims) that change at different rates and have different technical profiles. It is also a training project meant to exercise Node.js, Python, and Java toolchains, scanning, and AI-assisted development across stacks.

## Decision
Split the system into 8 backend services plus 2 frontends, aligned to business capabilities, behind one API gateway. Choose the language per service by fit:

| Service | Language / framework | Rationale |
|---|---|---|
| api-gateway | Node.js / Express | Lightweight I/O proxy, rich middleware (http-proxy-middleware, express-rate-limit, jose) |
| auth-service | Node.js / NestJS | Structured modules, guards, and DI suit auth; strong Passport/JWT ecosystem |
| catalog-service | Node.js / Express | Document-shaped CRUD over MongoDB; JSON end to end |
| quote-service | Python / FastAPI | Numeric pricing rules, Pydantic validation, fast to iterate on formulas |
| notification-service | Python / FastAPI + worker | Simple consumer + templating (Jinja2) |
| claims-service | Python / FastAPI | Form/file uploads, straightforward workflow |
| policy-service | Java 21 / Spring Boot 3 | Core transactional system of record; strong typing, JPA, scheduling, state machine |
| payment-service | Java 21 / Spring Boot 3 | Money handling, transactions, idempotency, Resilience4j |
| frontends | React + TypeScript (Vite) | Two SPAs (customer, admin/agent) sharing a component style |

## Consequences
- ➕ Independent deploy/scale per capability; failures in notifications/claims don't block purchase.
- ➕ Each team/agent can work from one service folder with its own `CLAUDE.md` and skill.
- ➖ Three toolchains to maintain: CI must build/test/scan npm, pip, and Maven.
- ➖ Distributed-systems cost: network failures, eventual consistency, contract drift. Mitigated by contracts-first (OpenAPI/AsyncAPI), outbox + idempotent consumers, and correlation IDs.
- Shared conventions (error shape, health endpoint, logging, JWT verification) are specified once in `02-architecture.md` and implemented per stack.

## Alternatives considered
- **Modular monolith (single language):** simpler ops, but defeats the training goal and couples release cadence.
- **All Java or all Node:** uniform tooling, but Python is a better fit for pricing/notification scripting and Java for transactional cores.
