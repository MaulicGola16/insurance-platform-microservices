# ADR-0006: Document storage on Azure Blob Storage

- **Status:** Accepted
- **Date:** 2026-12-02

## Context
Claim uploads (claims-service), policy PDFs (policy-service) and knowledge-base uploads (rag-service) lived on
per-service Docker volumes (ADR-0002). Volumes don't survive moving hosts, can't be shared across replicas, and
rag-service discarded the original file after extracting text. 02-architecture §8 anticipated an object-store
abstraction.

## Decision
1. Each of these services stores document bytes through a small `ObjectStore` interface
   (`app/services/object_store.py`): `put / get / delete / ensure_ready / check`, addressed by a server-generated
   relative key (validated; no `..`, no absolute paths).
2. **Azure Blob Storage** backend: Blob REST API with **Shared Key** auth (account name + key), plain `httpx`,
   no vendor SDK (same approach as ADR-0005). 3 attempts with backoff on 408/429/5xx/network errors.
   One **private** container per service (`claim-documents`, `policy-documents`, `knowledge-documents`),
   created on startup if missing. No public access, no SAS links — bytes are always streamed back through the
   owning service, which enforces role + ownership.
3. **Local fallback**: when `AZURE_STORAGE_ACCOUNT_NAME` is empty the same keys map to the service's local volume.
   Tests use the local backend and a mock transport; an optional live test runs against **Azurite** only
   (`AZURITE_BLOB_ENDPOINT`). Tests never call real Azure.
4. DB columns keep the object key (`claim_documents.storage_path`, `policies.document_path`,
   `document.storage_key` — new, nullable, migration rag 0002). Legacy absolute paths are mapped to keys.
5. Migration: policy PDFs are re-rendered into the store on first download if missing; claim documents are copied
   with `python -m app.migrate_storage` (claims-service); old KB documents simply have `hasFile=false`.
6. New endpoint `GET /knowledge/documents/{id}/file` (AGENT, ADMIN) and `Document.hasFile` in `knowledge.yaml`.
   `/health` on the three services reports `checks.storage` + `checks.storageBackend` (informational).

## Consequences
- Config: `AZURE_STORAGE_ACCOUNT_NAME`, `AZURE_STORAGE_ACCOUNT_KEY`, optional `AZURE_STORAGE_BLOB_ENDPOINT`,
  `AZURE_STORAGE_CONTAINER_{CLAIMS,POLICY,KNOWLEDGE}` in the root `.env`. The account key grants full account
  access: keep it only in `.env` / a secret store, rotate via the portal's key1/key2. Production on Azure should move
  to managed identity (Entra ID) — a later ADR.
- The module is copied per service (no shared library across services, ADR-0001); keep the copies identical.
