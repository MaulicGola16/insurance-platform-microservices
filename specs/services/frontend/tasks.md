# frontend — Tasks

## Phase 1 — Scaffold (both portals)
- [ ] T-01 Create `customer-portal` and `admin-portal` with Vite React-TS; strict `tsconfig`; ports 5173 / 5174; dev proxy `/api → :8080`.
- [ ] T-02 Add pinned deps (Router, TanStack Query, RHF + Zod, Axios, Tailwind); ESLint 9 + jsx-a11y + Prettier; `npm run lint`, `typecheck`, `test`, `e2e` scripts.
- [ ] T-03 `npm run gen:api` with openapi-typescript from `specs/contracts/openapi/*.yaml` → `src/api/types/`.
- [ ] T-04 Dockerfile (multi-stage → nginx:alpine, non-root) + `nginx.conf` (SPA fallback, `/api` proxy, security headers/CSP); `.env.example`.
- [ ] T-05 Vitest + RTL + MSW setup with render helper (QueryClient + Router + Auth); coverage v8 threshold 70%.

## Phase 2 — Shared foundations (per portal)
- [ ] T-06 `lib/money.ts` paise → `₹12,345.67` (BR-1); tests.
- [ ] T-07 `lib/errors.ts` map error `code` → message, field errors from `details` (BR-9, BR-10); tests.
- [ ] T-08 `auth/tokenStore` (memory access token, sessionStorage refresh token) (BR-3); tests.
- [ ] T-09 `api/client.ts` with auth header, `X-Correlation-Id`, single-flight refresh on 401 + replay, logout on failure (BR-3); tests.
- [ ] T-10 AuthProvider, `RequireAuth`, `RequireRole` guards (BR-4); tests.
- [ ] T-11 UI kit: Button, Field, Select, Money, DataTable, Pagination, ErrorBanner (with correlationId), EmptyState, ConfirmDialog — accessible (BR-12).

## Phase 3 — customer-portal (FR-UI-1)
- [ ] T-12 Login / signup pages with zod rules matching `auth.yaml`; `next` redirect (BR-5); 423/429 messages.
- [ ] T-13 Product list with type filter + product detail (FR-CAT-1).
- [ ] T-14 Quote form driven by plan options & risk basis; quote result with breakdown; save (FR-QUO-1, 2, 4).
- [ ] T-15 Compare 2–3 quotes page (FR-QUO-3).
- [ ] T-16 Checkout → `POST /policies`; handle `QUOTE_EXPIRED` / `QUOTE_USED` (FR-POL-1).
- [ ] T-17 Pay page: method + mock outcome (`tok_mock_success` / `tok_mock_fail`), one Idempotency-Key per attempt, disabled while pending (BR-6, BR-7); tests incl. double-click.
- [ ] T-18 Policy detail with polling to ACTIVE, policy number, PDF download (BR-8, FR-POL-3).
- [ ] T-19 My policies list; renew (fresh quote → `/renew`), cancel with reason (FR-POL-5, 6).
- [ ] T-20 My saved quotes, payments, notifications, profile/logout pages (FR-PAY-5, FR-NOT-3).
- [ ] T-21 Claims (flagged, BR-11): list, new claim form, detail with document upload (size/type pre-check) (FR-CLM-1, 2, 5).

## Phase 4 — admin-portal (FR-UI-2)
- [ ] T-22 Login that refuses CUSTOMER role; role-aware nav (ADMIN vs AGENT) (BR-4).
- [ ] T-23 Products list (incl. inactive), create/edit, activate/deactivate (FR-CAT-2).
- [ ] T-24 Plan create/edit with coverage, options, add-ons (FR-CAT-2).
- [ ] T-25 Premium-rule editor with band arrays + overlap validation; show `INVALID_BANDS` (FR-CAT-3).
- [ ] T-26 Users: list/filter by role, create AGENT/ADMIN, enable/disable, assign agent (FR-AUTH-4).
- [ ] T-27 AGENT: my customers, customer detail (policies, saved quotes), quote & buy on behalf (FR-QUO-5, FR-POL-1).
- [ ] T-28 Policies list with filters + detail; ADMIN cancel (FR-POL-4, 6).
- [ ] T-29 Payments list/detail; ADMIN refund form with Idempotency-Key (FR-PAY-4).
- [ ] T-30 Claims review: list, detail with documents, status transitions with amount/reason (flagged) (FR-CLM-4, 5).
- [ ] T-31 Notifications log with retry; template editor (ADMIN) (FR-NOT-3).

## Phase 5 — E2E & quality
- [ ] T-32 Playwright: customer buy flow end to end against docker compose (acceptance 1–5).
- [ ] T-33 Playwright: agent restrictions and CUSTOMER refused in admin-portal (acceptance 6–7); premium rule overlap (acceptance 8).
- [ ] T-34 Coverage ≥ 70% per app; `tsc --noEmit` and ESLint clean; `npm audit` no High/Critical; Trivy image scan.
- [ ] T-35 a11y check (axe in Playwright) on buy-flow pages (BR-12).
- [ ] T-36 Fill `frontend/<portal>/CLAUDE.md` (port, scripts, folder conventions, API client rules).

## Definition of Done
- [ ] Every page in the spec's route tables exists and calls only the listed `/api` endpoints.
- [ ] Generated API types are up to date with the OpenAPI contracts; type-check passes.
- [ ] Acceptance criteria 1–8 pass (Playwright).
- [ ] Coverage ≥ 70%, lint/type-check clean, no High/Critical dependency or image findings.
- [ ] Both portals served via `docker compose up` (5173 / 5174) proxying `/api` to the gateway.

## Phase AI — Assistant, knowledge base and escalations (ADR-0005)
Contracts: `specs/contracts/openapi/assistant.yaml`, `specs/contracts/openapi/knowledge.yaml`.
- [x] T-AI-1 `ChatWidget` in both portals (`src/components/ChatWidget.tsx` + `.css`): floating launcher, dialog panel, user/assistant bubbles, citation chips (excerpt on hover), "Used: <tools>" line, escalation callout for a returned `task`, warning style when `blocked`, starter prompts, Enter sends / Shift+Enter newline, `conversationId` kept across turns, "New chat" resets, Escape closes and returns focus, `aria-live` message list, full-width panel under 480 px.
- [x] T-AI-2 Customer portal renders the widget when signed in; build tracker lists "AI assistant" and "RAG knowledge base".
- [x] T-AI-3 Admin portal "Knowledge base" view: document list (AGENT read-only); ADMIN upload (multipart PDF/TXT/MD + title, docType, audience, productType), delete with inline confirm, "Re-index embeddings".
- [x] T-AI-4 Admin portal "AI escalations" view: OPEN/All filter, task table, Approve / Reject / Mark done with a required inline note → `POST /assistant/tasks/{id}/resolve`.
- [x] T-AI-5 Admin portal shows the contract's error `message` instead of raw status text.
- [x] T-AI-6 Customer portal test setup (`src/test/setup.ts`, testing-library cleanup) and `ChatWidget.test.tsx` (open/focus, send + citations + tools, conversationId reuse + reset, Shift+Enter, escalation, blocked, API error, Escape). ESLint global ignore fixed so `dist/` is not linted.
