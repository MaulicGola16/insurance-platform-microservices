# Nexora Insurance Platform

A microservices insurance platform. Customers browse products, get quotes, buy and pay for policies, file claims with supporting documents, and ask an AI assistant about their cover. Admins and agents manage the catalog, policies, payments, notifications, the knowledge base and the claims review queue.

Built spec-first: the specs, contracts and ADRs in [`specs/`](specs/) are the source of truth, and the code follows them.

- **Backend:** 10 Python 3.14 + FastAPI services, one PostgreSQL database per service
- **Frontend:** two React + TypeScript (Vite) portals
- **Messaging:** RabbitMQ (outbox pattern, idempotent consumers)
- **AI:** Azure OpenAI on Microsoft Foundry (`gpt-4.1-mini` + `text-embedding-3-small`), RAG on pgvector
- **Documents:** Azure Blob Storage (claim uploads, policy PDFs, knowledge-base originals)

Each Azure integration has an offline fallback, so the whole platform also runs locally with no cloud account.

---

> **Project brief:** [docs/Nexora_Project_Brief.pdf](docs/Nexora_Project_Brief.pdf) — every feature as tickets with acceptance criteria, the API reference and the final acceptance test (rebuild with `python docs/brief/build_brief.py`).

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    CP[Customer portal :5173]
    AP[Admin portal :5174]
  end
  CP & AP --> GW[API gateway :8080<br/>JWT, rate limits, routing]
  GW --> AUTH[auth :3001]
  GW --> CAT[catalog :3002]
  GW --> QUO[quote :8001]
  GW --> POL[policy :8081]
  GW --> PAY[payment :8082]
  GW --> CLM[claims :8003]
  GW --> NOT[notification :8002]
  GW --> RAG[rag :8004]
  GW --> AGT[agent :8005]
  AGT --> RAG
  POL & PAY & CLM -. events .-> MQ[(RabbitMQ)]
  MQ -.-> NOT & POL & PAY
  RAG & AGT & CLM --> AOAI[(Azure OpenAI)]
  POL & CLM & RAG --> BLOB[(Azure Blob Storage)]
  AUTH & CAT & QUO & POL & PAY & CLM & NOT & RAG & AGT --> PG[(PostgreSQL + pgvector)]
```

All public traffic goes through the gateway at `http://localhost:8080/api/<service-prefix>/...`. Every service checks the JWT again itself (via JWKS) and enforces role and ownership rules.

| Service | Port | Responsibility | Datastore |
|---|---|---|---|
| [customer-portal](frontend/customer-portal) | 5173 | Catalog, quotes, policies (PDF download), payments, claims with documents, AI chat | – |
| [admin-portal](frontend/admin-portal) | 5174 | Operations tables, claims and KYC review, AI guardrails, knowledge base, AI escalations | – |
| [api-gateway](services/api-gateway) | 8080 | Routing, JWT verification, rate limits, CORS, correlation IDs | Redis |
| [auth-service](services/auth-service) | 3001 | Signup/login, RS256 JWTs + JWKS, refresh rotation, service tokens | `auth_db` |
| [catalog-service](services/catalog-service) | 3002 | Products, plans, add-ons, versioned premium rules | `catalog_db` |
| [quote-service](services/quote-service) | 8001 | Premium calculation, compare, single-use quotes | `quote_db` + Redis |
| [policy-service](services/policy-service) | 8081 | Policy lifecycle, numbering, PDFs, renewals, pro-rata cancellation | `policy_db` + Blob |
| [payment-service](services/payment-service) | 8082 | Premium payments (mock gateway), idempotency, refunds | `payment_db` |
| [notification-service](services/notification-service) | 8002 | Email/SMS from domain events (API + worker), MailHog locally | `notification_db` |
| [claims-service](services/claims-service) | 8003 | File claims, documents, AI pre-assessment + human review workflow | `claims_db` + Blob |
| [rag-service](services/rag-service) | 8004 | Knowledge base, embeddings, grounded answers with citations | `rag_db` (pgvector) + Blob |
| [agent-service](services/agent-service) | 8005 | Tool-calling AI assistant with guardrails and human escalation | `agent_db` |
| [kyc-service](services/kyc-service) | 8006 | KYC: ID pattern + keyword checks, AI document read-out, admin approval; cover eligibility | `kyc_db` + Blob |

Infrastructure: PostgreSQL 16 + pgvector (host port **55432**), Redis 6379, RabbitMQ 5672 (UI 15672), MailHog SMTP 1025 (UI 8025).

---

## Quick start (Docker)

Prerequisites: **Docker Desktop**, plus **Python 3.14** to generate the JWT signing key once.

```bash
# 1. Local configuration (git-ignored). Dummy values work as-is for an offline run.
cp .env.example .env

# 2. JWT signing key for auth-service (once; written to infra/keys/, git-ignored)
cd services/auth-service && pip install -r requirements.txt && python -m app.keys ../../infra/keys && cd ../..

# 3. Build and start everything
docker compose -f infra/docker-compose.yml --env-file .env up -d --build
```

Open:

| URL | What |
|---|---|
| http://localhost:5173 | Customer portal |
| http://localhost:5174 | Admin / agent portal |
| http://localhost:8080/health | Gateway health |
| http://localhost:8025 | MailHog (emails sent by the platform) |
| http://localhost:15672 | RabbitMQ management |

Every service has a `GET /health`. The AI and storage services report which mode they run in (`AZURE_OPENAI` / `LOCAL_FALLBACK`, `AZURE_BLOB` / `LOCAL`).

All containers use `restart: unless-stopped`, so they come back after a reboot once Docker Desktop is running. To have Docker Desktop itself start at login, enable *Settings → General → Start Docker Desktop when you sign in*.

> If your Postgres volume was created before the AI services existed, run `./scripts/create-ai-databases.sh` once and then `up -d` again.

### Demo accounts (local seed data only)

| Role | Email | Password |
|---|---|---|
| Admin | `admin@example.local` | `Demo@12345` |
| Agent | `agent@example.local` | `Demo@12345` |
| Customer | `asha@example.local` | `Demo@12345` |
| Customer | `ravi@example.local` | `Demo@12345` |

These come from `services/auth-service/app/seed.py` and are for local development only.

---

## Docker Hub images

Every service has its own Dockerfile and a published image on Docker Hub
([hub.docker.com/u/maulic16](https://hub.docker.com/u/maulic16)), tagged `1.0.0` and `latest`:

| Image | Built from |
|---|---|
| `maulic16/nexora-api-gateway`, `-auth-service`, `-catalog-service`, `-quote-service`, `-policy-service`, `-payment-service`, `-notification-service`, `-notification-worker`, `-claims-service`, `-rag-service`, `-agent-service`, `-kyc-service` | `services/<name>/Dockerfile` |
| `maulic16/nexora-customer-portal`, `maulic16/nexora-admin-portal` | `frontend/<name>/Dockerfile` |
| `maulic16/nexora-postgres` (also tagged `16-pgvector`) | `infra/postgres/Dockerfile` (PostgreSQL 16 + pgvector) |

Run the whole platform from those images, with no local build (`infra/docker-compose.hub.yml` swaps the build for the
published image; configuration, volumes and health checks come from `infra/docker-compose.yml`):

```bash
docker compose -f infra/docker-compose.yml -f infra/docker-compose.hub.yml --env-file .env pull
docker compose -f infra/docker-compose.yml -f infra/docker-compose.hub.yml --env-file .env up -d --no-build
```

Pin a release with `NEXORA_TAG=1.0.0`. The images hold no secrets: `.env` and the JWT key pair (`infra/keys`, created
with `python -m app.keys infra/keys` in `services/auth-service`) are supplied at run time. New versions are published
by the release workflow (see [CI/CD](#cicd)), not by hand.

## CI/CD

GitHub Actions, decided in [ADR-0012](specs/adr/0012-ci-cd-github-actions.md).

**CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on every pull request and push to `main`:

| Job | What it checks |
|---|---|
| `py / <service>` (11) | `ruff check`, Alembic migrations + `pytest --cov=app` (70% gate) on a throwaway pgvector PostgreSQL, `pip-audit` |
| `web / <portal>` (2) | ESLint (customer-portal), `tsc`, Vitest, `npm audit --audit-level=high` |
| `checks` | shared guardrail modules identical, Gitleaks (full history), Semgrep (OWASP, Python, TS/JS, secrets, JWT) |
| `image / <image>` (15) | Docker build + Trivy scan (fails on fixable HIGH/CRITICAL) |

**CD** ([`.github/workflows/release.yml`](.github/workflows/release.yml)) runs when you push a version tag:

```bash
git tag v1.1.0
git push origin v1.1.0
```

It re-runs the whole CI as a gate, pushes all 15 images to Docker Hub as `1.1.0`, `1.1` and `latest` (with SBOM and
provenance), then creates the GitHub Release. A pre-release tag such as `v1.2.0-rc.1` is pushed under that tag only.

One-time repository setup (GitHub → Settings):
1. *Secrets and variables → Actions*: variable `DOCKERHUB_USERNAME` = your Docker Hub user, secret `DOCKERHUB_TOKEN` =
   a Docker Hub access token with Read & Write scope (Docker Hub → Account settings → Personal access tokens).
2. *Branches*: protect `main` and require the CI checks to pass before merging.

## Azure integration

All Azure settings live in the root `.env`, which is **git-ignored**. Never commit real keys, and rotate any key that has been shared.

### Azure OpenAI (Microsoft Foundry): used by rag-service and agent-service

```dotenv
AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com
AZURE_OPENAI_API_KEY=<key>
AZURE_OPENAI_CHAT_DEPLOYMENT=gpt-4.1-mini              # deployment name
AZURE_OPENAI_EMBEDDING_DEPLOYMENT=text-embedding-3-small  # must produce 1536 dimensions
```

- With an empty endpoint, both services fall back to deterministic local models (hashed embeddings and extractive answers). Tests always use this mode and never call Azure.
- The services use the OpenAI-compatible `/openai/v1` API over plain `httpx`, with no vendor SDK ([ADR-0005](specs/adr/0005-ai-services-azure-openai-pgvector.md)).
- After switching embedding models, rag-service re-embeds the knowledge base on startup. You can also trigger it from the admin portal (*Re-index embeddings*).

### Azure Blob Storage: claim uploads, policy PDFs, knowledge-base originals

```dotenv
AZURE_STORAGE_ACCOUNT_NAME=<account>
AZURE_STORAGE_ACCOUNT_KEY=<key1 or key2>
AZURE_STORAGE_BLOB_ENDPOINT=            # optional, e.g. Azurite; empty = https://<account>.blob.core.windows.net
AZURE_STORAGE_CONTAINER_CLAIMS=claim-documents
AZURE_STORAGE_CONTAINER_POLICY=policy-documents
AZURE_STORAGE_CONTAINER_KNOWLEDGE=knowledge-documents
```

- Each service owns one **private** container, which it creates on startup. Files are always streamed back through the owning service, which enforces access, so there are no public links or SAS URLs ([ADR-0006](specs/adr/0006-document-storage-azure-blob.md)).
- With an empty account name, documents stay on the per-service Docker volumes.
- **Moving existing files to Blob:**
  - Policy PDFs are re-rendered into Blob automatically on first download.
  - Claim documents are copied with `docker exec <claims-container> python -m app.migrate_storage`.
  - Original files of the sample knowledge-base documents are stored automatically by the startup seed.

After editing `.env`, recreate the affected services:

```bash
docker compose -f infra/docker-compose.yml --env-file .env up -d policy-service claims-service rag-service agent-service kyc-service
```

---

## Features at a glance

**Customer portal**
- Browse products and plans, create quotes, buy and pay for policies (mock card gateway)
- Download the policy schedule PDF
- File claims, attach typed supporting documents against a per-product checklist (PDF/JPEG/PNG, up to 10 MB, 5 per claim), and **submit them for review**. The customer sees progress only, never the AI's verdict.
- AI assistant that answers from your own policies and the knowledge base, with sources
- **AI policy finder** ([ADR-0010](specs/adr/0010-ai-policy-finder.md)): answer a few questions (age, family, income, budget, vehicle, goals) and get up to 3 plans you can actually buy, with reasons, watch-outs, a suggested cover and a KYC eligibility hint. The AI only ranks plans the system already shortlisted.
- **Product filters**: category chips, search, budget and sort across 13 products (5 health, 4 motor, 4 life).
- **KYC**: enter name, date of birth and ID (PAN / Aadhaar / passport / driving licence / voter ID), upload ID and optional income / address proof, submit. Needed to file claims and to buy cover above ₹1,00,000.

**Admin / agent portal**
- Tables for catalog, policies (with PDF), payments and notifications (recipients masked)
- Claims queue: filter by status, view documents, and move a claim through *Start review → Approve (amount + reason) / Reject (reason) → Mark paid*. Admins decide; agents see a read-only view.
- **AI claim assessment, human in the loop** ([ADR-0007](specs/adr/0007-ai-claim-assessment-human-in-the-loop.md)): gpt-4.1-mini reads the bills, reports and photos, checks them against the policy rules and wording, and recommends *approve / reject / needs more info*. It gives a confidence score, a suggested amount, red flags and findings for each document. The AI never changes a claim. An admin **accepts** the verdict, which applies it, or **overrides** it with a note and decides manually. Verdicts go stale if documents change afterwards.
- **KYC reviews** ([ADR-0008](specs/adr/0008-kyc-verification-and-cover-eligibility.md)): per document the keyword checks (issuer markers, specimen words), pattern checks (ID number, date of birth, name, income) and the AI read-out; the admin approves (optionally marking income verified), rejects or asks for a resubmission.
- **AI guardrails dashboard** ([ADR-0009](specs/adr/0009-ai-guardrails.md)): blocked prompts, instructions found in documents, every record an AI flow read (allowed / denied), redacted or blocked replies and rejected model output — across the assistant, knowledge Q&A, claim assessment and KYC.
- Knowledge base: upload PDF/TXT/Markdown, download originals, delete, re-index embeddings
- AI escalations raised by the assistant for human follow-up

**Testing KYC:** the KYC page lists fictitious test identities (Ravi Kumar, Meera Iyer, Arjun Mehta) with PAN, Aadhaar, passport, driving licence, voter ID, Form 16 and utility-bill PDFs, plus negative samples (wrong number, SPECIMEN, prompt injection). Regenerate them with `python scripts/generate-kyc-samples.py`. All data is invented and marked as synthetic.

**Cover eligibility** (enforced by policy-service at purchase, rules owned by kyc-service):

| Sum insured | Needs |
|---|---|
| up to ₹1,00,000 | nothing |
| ₹1,00,000 – ₹5,00,000 | verified KYC; the quoted age must match the verified date of birth |
| above ₹5,00,000 | also verified income; cover ≤ 10× income (health) / 20× (life) |

**AI guardrails** (all four AI flows): prompt validation (Unicode normalisation, hidden characters, injection and
jailbreak patterns incl. base64-encoded ones, length / repetition limits, PII masking) → record access through the
owning service with the caller's rights, logged → response validation (strict schemas, PII masking, system-prompt leak
blocking, ids and amounts must come from the records the AI was given, domain rules override the model).

**Claim states:** `SUBMITTED → UNDER_REVIEW → APPROVED | REJECTED`, `APPROVED → PAID` (a claim can also be rejected straight from `SUBMITTED`).

---

## Development

Each service is self-contained. Read its `CLAUDE.md` and `specs/services/<service>/` before changing it.

**Python services**

```bash
cd services/<service>
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # .venv/bin on Linux/macOS
pytest --cov=app          # coverage gate: 70%
ruff check .
```

- Integration tests need a real PostgreSQL. The test fixtures start a temporary cluster with local `initdb`, or use `TEST_DATABASE_URL`.
- rag-service needs **pgvector**, so point `TEST_DATABASE_URL` at a pgvector container, e.g. the `insurance-platform/postgres:16-pgvector` image.
- Optional live Blob test: set `AZURITE_BLOB_ENDPOINT=http://127.0.0.1:10000/devstoreaccount1` with the Azurite emulator running.

**Portals**

```bash
cd frontend/<portal>
npm ci
npm run dev        # Vite dev server
npm test           # Vitest
npm run build      # typecheck + production build
npm run lint       # customer-portal
```

Set `VITE_API_BASE_URL` (or the Docker build arg of the same name) to point a portal at a different gateway. The default is `http://localhost:8080/api`.

**Security scans:** `./scripts/scan-all.sh` (see [`harness/`](harness/) for the dependency, code-scanning and secrets policy).

---

## Repository layout

```
frontend/            customer-portal, admin-portal (React + TS, Vite, nginx images)
services/            one folder per backend service (FastAPI, Alembic, tests)
infra/               docker-compose.yml, Postgres image with pgvector, DB init scripts
specs/               constitution, requirements, architecture, domain model,
                     per-service spec/plan/tasks, OpenAPI + AsyncAPI contracts, ADRs
harness/             security guardrails and tooling policies
scripts/             helper scripts (AI DB creation, security scans)
```

### Key decisions (ADRs)

| ADR | Decision |
|---|---|
| [0001](specs/adr/0001-microservices-and-languages.md) | Microservices |
| [0002](specs/adr/0002-database-per-service.md) | Database per service |
| [0003](specs/adr/0003-messaging-rabbitmq.md) | RabbitMQ messaging with outbox |
| [0004](specs/adr/0004-python-fastapi-postgres-everywhere.md) | Python + FastAPI + PostgreSQL everywhere |
| [0005](specs/adr/0005-ai-services-azure-openai-pgvector.md) | AI services on Azure OpenAI + pgvector |
| [0006](specs/adr/0006-document-storage-azure-blob.md) | Document storage on Azure Blob |
| [0007](specs/adr/0007-ai-claim-assessment-human-in-the-loop.md) | AI claim assessment with a human in the loop |
| [0008](specs/adr/0008-kyc-verification-and-cover-eligibility.md) | KYC verification and sum-insured eligibility |
| [0009](specs/adr/0009-ai-guardrails.md) | AI guardrails: prompt validation, record access audit, response validation |
| [0010](specs/adr/0010-ai-policy-finder.md) | AI policy finder with deterministic shortlist and validated ranking |
| [0011](specs/adr/0011-underwriting-queue.md) | Underwriting queue, claim filing rules, admin users and audit |
| [0012](specs/adr/0012-ci-cd-github-actions.md) | CI/CD with GitHub Actions and Docker Hub releases |
| [0013](specs/adr/0013-multi-agent-langgraph.md) | Multi-agent workflows with LangGraph and LangChain |
| [0014](specs/adr/0014-in-house-chatbot-and-agent-memory.md) | In-house chatbot engine (LLM as fallback) and agent memory |

---

## Conventions

- **Money:** integer paise + `currency` (`INR`); never floats
- **Time:** UTC, ISO-8601
- **IDs:** UUIDv4
- **Errors:** `{ code, message, details?, correlationId }` with an UPPER_SNAKE `code`
- **Logging:** structured JSON with a correlation ID; never passwords, tokens or full PII
- **Naming:** REST paths plural kebab-case, JSON camelCase, DB tables snake_case, event keys `domain.event_name`
- **Config:** environment variables only. Each service ships a `.env.example` with dummy values.
