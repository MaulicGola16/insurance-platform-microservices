# Security Guardrails

Rules for humans **and** AI agents working in this repo. Enforced by `.claude/settings.json`, hooks, CI and review.

## 1. Secrets
- Never commit secrets. Config comes from env vars; only `.env.example` (dummy values) is committed. `.env*` (except `.env.example`) is git-ignored.
- Agents must not read `.env`, `*.pem`, `*.key`, or `secrets/**` — denied in `.claude/settings.json`.
- `PreToolUse` hook `.claude/hooks/block-secrets.sh` blocks writes containing private keys, AWS/GCP/GitHub/Stripe-style tokens, or `password|secret|api_key = "<literal>"` assignments.
- Gitleaks runs in CI on every push; a finding fails the build. If a secret leaks: rotate first, then purge history.
- JWT signing keys are generated locally by `scripts/` into a git-ignored folder and mounted into auth-service.

## 2. Input & output
- Validate every request body, query and path param at the boundary (class-validator / Pydantic / Jakarta Validation). Reject unknown fields on write endpoints.
- Use parameterised queries / ORM only. No string-built SQL, Mongo `$where`, or shell commands.
- File uploads (claims): allowlist by magic bytes, size limits, random server-side filenames, stored outside web root.
- Templates (notification): Jinja2 `SandboxedEnvironment`, autoescape on for HTML.
- Error responses never include stack traces, SQL, or internal hostnames.

## 3. Data protection
- Passwords: bcrypt cost ≥ 12. Refresh tokens stored hashed.
- No card data in our services — payment uses gateway tokens only.
- Logs: no passwords, tokens, full email/phone, or document contents. Mask in API responses where noted in contracts.
- Monetary amounts are integers (paise).

## 4. Transport & headers
- Gateway sets: `helmet` defaults, strict CORS (5173, 5174 only locally), `X-Content-Type-Options`, no `X-Powered-By`.
- Request body limit 1 MB (10 MB on claim uploads).
- Rate limits at the gateway (see `authn-authz.md`).

## 5. Agent guardrails (Claude Code)
- Denied: reading secrets, `rm -rf`, `git push --force`, `git reset --hard`, `docker system prune`, `DROP DATABASE`, `curl | sh`.
- Allowed without prompt: tests, lints, builds, read-only git.
- Agents do not disable hooks, skip tests, lower coverage thresholds, or add `# nosec` / `@SuppressWarnings` / `// NOSONAR` without a justification comment and user approval.
- Agents may not install new dependencies without following `dependency-policy.md`.
- Anything outward-facing (push, PR, publishing) requires explicit user approval.

## 6. OWASP Top 10 mapping
| Risk | Control |
|---|---|
| A01 Broken access control | RBAC + ownership checks in each service; tests per role |
| A02 Crypto failures | RS256 JWT, bcrypt, TLS in non-local envs |
| A03 Injection | Validation + ORM/parameterised queries; Semgrep rules |
| A04 Insecure design | SDD specs, ADRs, threat notes in each `spec.md` |
| A05 Misconfiguration | Hardened defaults, Trivy image scan, no debug in prod profiles |
| A06 Vulnerable components | `dependency-policy.md` scans in CI |
| A07 Auth failures | Lockout, rate limits, short-lived tokens, refresh rotation |
| A08 Integrity failures | Pinned deps + lockfiles, signed images (later) |
| A09 Logging failures | Structured logs with correlationId; auth events logged |
| A10 SSRF | No user-supplied URLs fetched server-side; outbound allowlist |
