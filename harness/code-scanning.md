# Code Scanning

## Tools
| Tool | What | Where it runs |
|---|---|---|
| **SonarQube** (Community, local via Docker on :9000) | Bugs, code smells, security hotspots, duplication, coverage | `scripts/scan-all.sh`, CI, SonarQube MCP for the agent |
| **Semgrep** | SAST rules: `p/owasp-top-ten`, `p/javascript`, `p/typescript`, `p/python`, `p/java`, `p/secrets`, `p/jwt` | pre-PR locally, CI |
| **Linters** | ESLint (+ `eslint-plugin-security`), Ruff (+ `S` bandit rules), Checkstyle/SpotBugs + FindSecBugs | PostToolUse hook, CI |

## Quality gate (fails the build)
- New code coverage < 70%
- Any new **Blocker/Critical** issue or **Vulnerability**
- Security hotspots not reviewed
- Duplicated lines on new code > 3%
- Semgrep findings of severity ERROR

## Coverage reports Sonar reads
| Stack | Report |
|---|---|
| Node | `services/<svc>/coverage/lcov.info` (Jest `--coverage`) |
| Python | `services/<svc>/coverage.xml` (`pytest --cov=app --cov-report=xml`) |
| Java | `services/<svc>/target/site/jacoco/jacoco.xml` |
| Frontend | `frontend/<portal>/coverage/lcov.info` (Vitest) |

## Local workflow
```bash
docker run -d --name sonarqube -p 9000:9000 sonarqube:community   # first time
export SONAR_TOKEN=<your local token>                              # never commit
./scripts/scan-all.sh            # tests+coverage → semgrep → sonar-scanner → dependency scans
```

## Handling findings
1. Fix true positives in the same change.
2. False positive → mark in SonarQube UI with a reason, or `// nosemgrep: <rule-id> — <why>` with reviewer approval.
3. Never lower the quality gate or exclude source folders to make a scan pass.
4. Agents: use the SonarQube MCP to read issues for the file being edited; report remaining issues in the task summary.
