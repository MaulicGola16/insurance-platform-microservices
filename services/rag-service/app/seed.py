"""Idempotent sample knowledge base: `python -m app.seed` (also on start when SEED_ON_START=true).

Ingests the Markdown files in app/seed_docs/ (skipping titles that already exist), then re-embeds any chunk
produced by a different embedding model, so switching from the local fallback to Azure OpenAI just works.
"""

import asyncio
from pathlib import Path
from typing import Any

from app.services.knowledge_service import KnowledgeService

SEED_DIR = Path(__file__).parent / "seed_docs"

SEED_DOCUMENTS: list[dict[str, Any]] = [
    {
        "file": "health-secure-policy-wording.md",
        "title": "Health Secure — policy wording (sample)",
        "docType": "POLICY_WORDING",
        "audience": "PUBLIC",
        "productType": "HEALTH",
    },
    {
        "file": "motor-shield-policy-wording.md",
        "title": "Motor Shield — policy wording (sample)",
        "docType": "POLICY_WORDING",
        "audience": "PUBLIC",
        "productType": "MOTOR",
    },
    {
        "file": "life-term-terms-and-conditions.md",
        "title": "Life Term — terms and conditions (sample)",
        "docType": "TERMS",
        "audience": "PUBLIC",
        "productType": "LIFE",
    },
    {
        "file": "claims-guide.md",
        "title": "How to make a claim (sample)",
        "docType": "CLAIM_GUIDE",
        "audience": "PUBLIC",
        "productType": None,
    },
    {
        "file": "faq.md",
        "title": "Frequently asked questions (sample)",
        "docType": "FAQ",
        "audience": "PUBLIC",
        "productType": None,
    },
    {
        "file": "kyc-requirements.md",
        "title": "KYC requirements and accepted documents (sample)",
        "docType": "TERMS",
        "audience": "PUBLIC",
        "productType": None,
    },
    {
        "file": "claim-settlement-rules.md",
        "title": "Claim settlement rules and standard deductions (sample)",
        "docType": "CLAIM_GUIDE",
        "audience": "PUBLIC",
        "productType": None,
    },
    {
        "file": "claims-handling-sop.md",
        "title": "Claims handling SOP — staff only (sample)",
        "docType": "SOP",
        "audience": "STAFF",
        "productType": None,
    },
]


async def seed(svc: KnowledgeService) -> dict[str, int]:
    created = originals = 0
    for spec in SEED_DOCUMENTS:
        if existing := await svc.find_by_title(spec["title"]):
            # backfill: sample docs seeded before originals were kept in document storage
            if await svc.attach_original(existing.id, (SEED_DIR / spec["file"]).read_bytes()):
                originals += 1
            continue
        await svc.ingest(
            data=(SEED_DIR / spec["file"]).read_bytes(),
            filename=spec["file"],
            title=spec["title"],
            doc_type=spec["docType"],
            audience=spec["audience"],
            product_type=spec["productType"],
            plan_id=None,
            created_by=None,
        )
        created += 1
    reindexed = await svc.reindex()
    return {"created": created, "originalsStored": originals, "reindexed": reindexed}


async def _main() -> None:  # pragma: no cover - CLI wrapper
    from app.main import create_app

    app = create_app()
    try:
        print(await seed(app.state.knowledge))
    finally:
        await app.state.engine.dispose()


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_main())
