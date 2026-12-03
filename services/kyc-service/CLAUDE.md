# kyc-service

Customer KYC (identity verification) and sum-insured eligibility (ADR-0008). Deterministic pattern / keyword checks +
an AI read-out of the documents; an ADMIN decides. Guardrails and access log per ADR-0009.

- **Port:** 8006 · **DB:** PostgreSQL `kyc_db` (`kyc_profile`, `kyc_document`, `kyc_check`, `guardrail_event`; Alembic)
- **Docs:** Azure Blob container `kyc-documents` (local dir fallback) · **AI:** Azure OpenAI vision; empty endpoint → checks only
- Spec: `specs/services/kyc-service/spec.md` · Contract: `specs/contracts/openapi/kyc.yaml`

## Commands
```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
alembic upgrade head                      # needs DATABASE_URL
uvicorn app.main:app_from_env --factory --reload --port 8006   # needs KYC_ID_PEPPER
pytest --cov=app                          # real Postgres (initdb on PATH or TEST_DATABASE_URL); gate 70 %
ruff check .
```

## Layout
- `app/services/kyc_rules.py` — pure rules: ID patterns (+ Verhoeff), keyword matching, document pattern checks, eligibility.
- `app/services/verification.py` — pipeline: read docs → AI read-out (`AzureReader` / `LocalReader`) → `evaluate()` guardrails → stored check.
- `app/services/ai_guardrails.py`, `guardrail_events.py` — **shared copies**; edit all four services together and run `python scripts/check-shared-modules.py`.
- `app/api/kyc.py` — customer `/kyc/me/**`, admin `/kyc/applications/**`, internal `/internal/kyc/**`.

## Rules most likely to be gotten wrong
- Never store, log or send the full ID number anywhere (HMAC + last 4 only; the model gets only type + last 4).
- The model's "it matches" is never trusted: `evaluate()` recomputes every match from the extracted fields.
- Customers never see `check`, recommendation, confidence or findings.
- Eligibility lives here only; policy-service and claims-service call the internal endpoints with a SERVICE token and fail closed.
