---
description: Run security scans for one service or the whole repo and summarise findings (e.g. /security-scan payment-service)
argument-hint: "[service-name | all]"
---

Run security scans for **$ARGUMENTS** (treat empty as `all`) per `harness/code-scanning.md` and `harness/dependency-policy.md`. Skip a tool if it is not installed and say so — do not install tools without asking.

1. Determine targets: `all` → every folder in `services/` and `frontend/`; otherwise `services/$ARGUMENTS` (or `frontend/$ARGUMENTS`).
2. Secrets: `gitleaks detect --source . --redact --no-banner`.
3. SAST: `semgrep --config p/owasp-top-ten --config p/secrets --error <target>`.
4. Dependencies, per stack in the target:
   - Node: `npm audit --audit-level=high`
   - Python: `pip-audit -r requirements.txt`
   - Java: `./mvnw -q org.owasp:dependency-check-maven:check -DfailBuildOnCVSS=7`
5. Images (only if built): `trivy image --severity HIGH,CRITICAL <image>`.
6. If the SonarQube MCP is available, fetch open issues and quality-gate status for the target paths.
7. Optionally delegate a code review of recent changes to the `security-reviewer` agent.

Report a single table: Severity · Tool · Location · Finding · Suggested fix. Then list tools skipped and why. Do not modify code in this command; propose fixes only.
