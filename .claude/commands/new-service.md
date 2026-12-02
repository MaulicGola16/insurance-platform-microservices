---
description: Scaffold a service from its spec, plan and skill (e.g. /new-service quote-service)
argument-hint: <service-name>
---

Scaffold **$ARGUMENTS** following spec-driven development. Do not implement business logic beyond what the first tasks require.

1. Read `specs/00-constitution.md`, `specs/02-architecture.md`, `specs/services/$ARGUMENTS/spec.md`, `plan.md`, `tasks.md`, the service's contract in `specs/contracts/`, and `.claude/skills/$ARGUMENTS/SKILL.md`.
2. If the spec, plan or contract is missing or contradicts the constitution, stop and report what is missing.
3. Create the folder layout from the skill / plan inside `services/$ARGUMENTS/` (or `frontend/` for portals). Keep existing placeholder files; fill them.
4. Add: dependency manifest with pinned versions, config loading from env, `.env.example` with dummy values, `GET /health`, structured JSON logger with correlationId, error handler returning the standard `Error` shape, JWT verification via JWKS, a multi-stage non-root `Dockerfile`, lint + test config with a 70% coverage threshold.
5. Add one smoke test (`/health` returns 200) and make it pass.
6. Fill `services/$ARGUMENTS/CLAUDE.md` if still empty (port, DB, endpoints, events, test command).
7. Tick the completed boxes in `specs/services/$ARGUMENTS/tasks.md`.
8. Run lint and tests. Report: files created, commands run with results, next unchecked task.
