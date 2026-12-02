# Dependency Policy

## Before adding a dependency
1. Check if the standard library or an existing dependency already does it.
2. Prefer well-maintained packages: release in the last 12 months, > 1 maintainer or org-backed, permissive license.
3. **Allowed licenses:** MIT, Apache-2.0, BSD-2/3, ISC, MPL-2.0. **Not allowed without approval:** GPL/AGPL/LGPL, SSPL, unlicensed.
4. Pin exact versions; commit the lockfile (`package-lock.json`, `requirements.txt` with `==` pins (generated from `requirements.in` by pip-tools), Maven explicit versions / BOM).
5. Use only official registries (npmjs, PyPI, Maven Central, Docker Hub official/verified images). No git URLs or tarballs.
6. Agents must state the package, version, and reason in their summary when adding a dependency.

## Scanners
| Ecosystem | Tool | Command | Fails on |
|---|---|---|---|
| Node | npm audit | `npm audit --audit-level=high` | High/Critical |
| Python | pip-audit | `pip-audit -r requirements.txt` | any known vuln with fix |
| Java | OWASP Dependency-Check | `./mvnw org.owasp:dependency-check-maven:check -DfailBuildOnCVSS=7` | CVSS ≥ 7 |
| Containers | Trivy | `trivy image --severity HIGH,CRITICAL --exit-code 1 <image>` | High/Critical |
| Secrets | Gitleaks | `gitleaks detect --source . --redact` | any finding |
| Filesystem/IaC | Trivy | `trivy fs --scanners vuln,misconfig .` | High/Critical |

## Base images
- Node: `node:20-alpine` · Python: `python:3.12-slim` · Java: `eclipse-temurin:21-jre-alpine` (build with `-jdk`).
- Multi-stage builds; run as non-root user; no build tools in the final image.

## Updating
- Patch/minor updates: allowed when tests + scans pass.
- Major updates: one per PR, with changelog notes.
- A Critical vuln with a fix available must be patched within 7 days; if no fix, document the risk/mitigation in the PR.
