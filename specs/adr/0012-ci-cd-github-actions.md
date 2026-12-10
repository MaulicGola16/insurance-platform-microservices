# ADR-0012: CI/CD with GitHub Actions and Docker Hub releases

- Status: Accepted
- Date: 2026-12-07
- Builds on: harness/code-scanning.md, harness/dependency-policy.md, the Docker Hub images (README)

## Context
Every check existed only as a local command (ruff, pytest with a 70% coverage gate, Vitest, tsc, ESLint, pip-audit,
npm audit, Semgrep, Gitleaks, Trivy), and images were tagged and pushed to Docker Hub by hand. Nothing stopped a
change that broke a service, or an image with known vulnerabilities, from reaching `main` or Docker Hub.

## Decision
1. **CI (`.github/workflows/ci.yml`)** runs on every pull request and push to `main`, all jobs in parallel:
   - `py / <service>` (11 jobs): `ruff check`, `alembic upgrade head` and `pytest --cov=app` against a throwaway
     `pgvector/pgvector:pg16` service container (`TEST_DATABASE_URL`, which every conftest already supports), then
     `pip-audit -r requirements.txt`. The coverage gate stays in each `pyproject.toml` (`fail_under = 70`).
     A service with no test files (notification-service today) is lint + audit only and gets a warning annotation.
   - `web / <portal>`: `npm ci`, ESLint (customer-portal), `tsc`, Vitest, `npm audit --audit-level=high`.
   - `checks`: `scripts/check-shared-modules.py` (ADR-0009), Gitleaks over the full history, Semgrep
     (`p/owasp-top-ten p/python p/typescript p/javascript p/secrets p/jwt`, fails on ERROR).
   - `image / <image>` (15 jobs): builds each Dockerfile with BuildKit (GitHub Actions layer cache) and scans it with
     Trivy, failing on HIGH/CRITICAL findings that have a fix (`--ignore-unfixed`).
2. **CD (`.github/workflows/release.yml`)** runs on a version tag `vX.Y.Z`: it calls `ci.yml` as a gate, then builds
   and pushes all 15 images to `<namespace>/nexora-<image>` with tags `X.Y.Z`, `X.Y` and `latest` (pre-release tags
   such as `v1.2.0-rc.1` get only their exact tag), with an SBOM and max-mode provenance attestation, and finally
   creates the GitHub Release with generated notes. Pushes to `main` publish nothing; `latest` always means the
   newest release.
3. **Supply chain.** Third-party actions are pinned to full commit SHAs (Dependabot updates them weekly); jobs get
   `contents: read` only, the release job alone gets `contents: write`; checkouts don't persist credentials. Docker
   Hub credentials are a repository variable `DOCKERHUB_USERNAME` and secret `DOCKERHUB_TOKEN` (an access token,
   never the account password), scoped to the `dockerhub` environment. The CI workflow receives no secrets.
4. **Image hardening to pass the Trivy gate.** Python runtime stages apply Debian security updates and drop pip
   (unused at runtime; its vendored certifi/urllib3 were the flagged packages). The portals apply Alpine updates and
   declare `USER 101`. The PostgreSQL image moves from 16.4 to 16.16 (same major, same on-disk format), applies Alpine
   updates, and replaces the entrypoint's `gosu` (a Go binary built with a CVE-flagged toolchain) with Alpine's
   `su-exec`, which takes the same arguments. claims-service and kyc-service had fallen behind the other services;
   their runtime pins now match rag-service (FastAPI 0.163.1 / Starlette 1.10.0, PyJWT 2.15.1, pydantic 2.14.3,
   pydantic-settings 2.16.3, python-multipart 0.0.34, uvicorn 0.54.0, alembic 1.20.1, asyncpg 0.32.0, structlog
   26.1.0), which clears the pip-audit and Trivy findings; both suites pass unchanged.
   *Amendment (2026-12-09):* the OS-update layer sits behind `ARG OS_UPDATES`, which CI and the release workflow
   set to the current UTC date. Otherwise the GitHub Actions layer cache keeps serving an `apt-get upgrade` /
   `apk upgrade` layer from before a fix was published, and Trivy fails on a CVE the distro has already fixed.
5. **Gitleaks allowlist** (`.gitleaks.toml`): default rules plus one entry, the Azurite emulator's published
   development key used in object-store unit tests.

## Consequences
- A red check blocks the merge once branch protection on `main` requires the CI checks (a GitHub setting).
- Releasing is `git tag vX.Y.Z && git push origin vX.Y.Z`; the manual `docker tag` / `docker push` steps are retired.
- OS package upgrades at build time make images slightly less reproducible; in exchange each release ships the
  current security fixes for its base image.
- SonarQube stays local (`scripts/scan-all.sh`); it needs a server and token CI doesn't have.
- Not covered yet: deployment to a running environment (Kubernetes / Azure Container Apps) and tests for
  notification-service.
