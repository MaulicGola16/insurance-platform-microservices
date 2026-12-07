"""`python -m app.seed` — default templates + a few demo notifications for demo customer asha (idempotent)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.models.notification import NotificationRow
from app.services import rendering
from app.services.templates import DEFAULTS, sample_context

ASHA = uuid.UUID("c0000000-0000-4000-8000-000000000001")
ASHA_EMAIL = "asha@example.local"
DEMO = [  # fixed ids/event ids → re-running inserts nothing new
    ("d0000000-0000-4000-8000-000000000001", "POLICY_PURCHASED", "SENT"),
    ("d0000000-0000-4000-8000-000000000002", "PAYMENT_SUCCEEDED", "SENT"),
    ("d0000000-0000-4000-8000-000000000003", "POLICY_ISSUED", "SENT"),
    ("d0000000-0000-4000-8000-000000000004", "RENEWAL_REMINDER", "FAILED"),
]


async def seed(engine: AsyncEngine) -> int:
    from app.services.notifier import Notifier

    class _Null:
        async def send(self, to: str, subject: str | None, body: str) -> None:
            return None

    await Notifier(engine, None, _Null(), _Null()).ensure_default_templates()  # type: ignore[arg-type]
    now = datetime.now(UTC)
    rows = []
    for i, (nid, code, status) in enumerate(DEMO):
        subject, html, _ = DEFAULTS[code]
        ctx = sample_context(code)
        created = now - timedelta(days=len(DEMO) - i)
        rows.append(
            {
                "id": uuid.UUID(nid),
                "user_id": ASHA,
                "channel": "EMAIL",
                "template": code,
                "to": ASHA_EMAIL,
                "subject": rendering.render(subject, ctx, html=False),
                "body": rendering.render(html, ctx, html=True),
                "status": status,
                "attempts": 3 if status == "FAILED" else 1,
                "last_error": "SMTPConnectError: demo failure" if status == "FAILED" else None,
                "source_event_id": uuid.UUID(nid),
                "created_at": created,
                "sent_at": created if status == "SENT" else None,
            }
        )
    async with engine.begin() as conn:
        result = await conn.execute(pg_insert(NotificationRow).values(rows).on_conflict_do_nothing())
        return int(result.rowcount)


async def _main() -> None:
    from app.core.config import get_settings

    engine = create_async_engine(get_settings().database_url)
    try:
        print(f"seeded {await seed(engine)} demo notification(s)")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
