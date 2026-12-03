"""Fail when copies of a shared module drift apart (ADR-0006 object store, ADR-0009 guardrails).

Usage: python scripts/check-shared-modules.py   (exit 1 on drift)
"""

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "services"
SHARED = {
    "app/services/ai_guardrails.py": ["kyc-service", "claims-service", "agent-service", "rag-service"],
    "app/services/guardrail_events.py": ["kyc-service", "claims-service", "agent-service", "rag-service"],
    "tests/unit/test_ai_guardrails.py": ["claims-service", "agent-service", "rag-service"],
    "app/services/object_store.py": ["kyc-service", "claims-service", "policy-service", "rag-service"],
}


_NOQA = re.compile(r"[ \t]+# noqa\b.*$", re.MULTILINE)


def digest(path: Path) -> str:
    """Line endings and `# noqa` comments are ignored: each service has its own lint rules."""
    text = _NOQA.sub("", path.read_text(encoding="utf-8").replace("\r\n", "\n"))
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def main() -> int:
    failed = False
    for rel, services in SHARED.items():
        digests = {svc: digest(ROOT / svc / rel) for svc in services if (ROOT / svc / rel).exists()}
        missing = [svc for svc in services if svc not in digests]
        if missing or len(set(digests.values())) > 1:
            failed = True
            print(f"DRIFT {rel}: {digests} missing={missing}")
        else:
            print(f"ok    {rel} ({len(digests)} copies)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
