"""Event-driven and scheduled transitions (BR-5..BR-9, BR-12). Each handler is one DB transaction."""

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.events.bus import add_event
from app.models.policy import PolicyRefundRow, PolicyRow, ProcessedEventRow, RenewalReminderRow
from app.services import rules
from app.services.documents import DocumentStore
from app.services.policy_service import cancel_locked

log = structlog.get_logger()
MAX_PAYMENT_FAILURES = 3
REMINDER_OFFSETS = (30, 7, 1)


class LifecycleService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        documents: DocumentStore,
        grace_days: int,
        clock: Callable[[], datetime],
    ) -> None:
        self.sessions = sessions
        self.documents = documents
        self.grace_days = grace_days
        self.clock = clock

    async def _first_delivery(self, s: AsyncSession, event_id: uuid.UUID, event_type: str) -> bool:
        """Consumer idempotency (ADR-0003): False if this eventId was already handled."""
        result = await s.execute(
            insert(ProcessedEventRow)
            .values(event_id=event_id, event_type=event_type, processed_at=self.clock())
            .on_conflict_do_nothing()
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    # ------------------------------------------------------------------ dispatch
    async def handle(self, routing_key: str, envelope: dict[str, Any]) -> None:
        event_id = uuid.UUID(envelope["eventId"])
        data = envelope["data"]
        if routing_key == "payment.succeeded":
            await self.on_payment_succeeded(event_id, uuid.UUID(data["policyId"]), int(data["amount"]))
        elif routing_key == "payment.failed":
            await self.on_payment_failed(event_id, uuid.UUID(data["policyId"]))
        elif routing_key == "payment.refund_processed":
            await self.on_refund_processed(
                event_id, uuid.UUID(data["refundId"]), uuid.UUID(data["policyId"]), int(data["amount"])
            )
        else:
            log.warning("unexpected_event", routing_key=routing_key)

    # ------------------------------------------------------------------ PaymentSucceeded (BR-6..BR-8)
    async def on_payment_succeeded(self, event_id: uuid.UUID, policy_id: uuid.UUID, amount: int) -> bool:
        """Returns True if the policy was activated by this event."""
        async with self.sessions.begin() as s:
            if not await self._first_delivery(s, event_id, "PaymentSucceeded"):
                log.info("duplicate_event_ignored", eventId=str(event_id))
                return False
            p = await s.get(PolicyRow, policy_id, with_for_update=True)
            if p is None:
                log.error("payment_for_unknown_policy", policyId=str(policy_id))
                return False
            if p.status != "PENDING_PAYMENT":
                # BR-8: late payment — no state change; ADMIN refunds manually
                log.warning("policy_late_payment", policyId=str(policy_id), status=p.status, amount=amount)
                return False
            if amount != p.premium_amount:
                log.error(
                    "payment_amount_mismatch", policyId=str(policy_id), expected=p.premium_amount, got=amount
                )
                return False
            now = self.clock()
            today = now.date()
            start = today
            if p.previous_policy_id is not None:
                prev = await s.get(PolicyRow, p.previous_policy_id)
                if prev is not None and prev.end_date is not None:
                    start = rules.renewal_start(today, prev.end_date)
            rules.require_transition(p.status, "ACTIVE")
            seq = int(await s.scalar(text("SELECT nextval('policy_number_seq')")) or 0)
            p.start_date = start
            p.end_date = rules.end_date(start, p.term_months)
            p.policy_number = rules.policy_number(p.product_type, today.year, seq)
            p.status = "ACTIVE"
            p.updated_at = now
            add_event(
                s,
                now,
                "PolicyIssued",
                "policy.issued",
                p.id,
                {
                    "policyId": str(p.id),
                    "policyNumber": p.policy_number,
                    "customerId": str(p.customer_id),
                    "productType": p.product_type,
                    "planName": p.plan_name,
                    "sumInsured": p.sum_insured,
                    "premiumAmount": p.premium_amount,
                    "startDate": p.start_date.isoformat(),
                    "endDate": p.end_date.isoformat(),
                    "documentUrl": f"/policies/{p.id}/document",
                    "previousPolicyId": str(p.previous_policy_id) if p.previous_policy_id else None,
                },
            )
        log.info("policy_activated", policyId=str(policy_id))
        # after commit: generate the PDF; failures are retried by generate_missing_documents()
        try:
            await self.generate_document(policy_id)
        except Exception as e:
            log.warning("pdf_generation_failed", policyId=str(policy_id), error=type(e).__name__)
        return True

    async def generate_document(self, policy_id: uuid.UUID) -> None:
        async with self.sessions.begin() as s:
            p = await s.get(PolicyRow, policy_id, with_for_update=True)
            if p is None or p.status != "ACTIVE" or p.document_path or not p.policy_number:
                return
            p.document_path = await self.documents.write(p)

    # ------------------------------------------------------------------ PaymentFailed (BR-9)
    async def on_payment_failed(self, event_id: uuid.UUID, policy_id: uuid.UUID) -> None:
        async with self.sessions.begin() as s:
            if not await self._first_delivery(s, event_id, "PaymentFailed"):
                return
            p = await s.get(PolicyRow, policy_id, with_for_update=True)
            if p is None or p.status != "PENDING_PAYMENT":
                return
            now = self.clock()
            p.failed_payment_count += 1
            p.updated_at = now
            if p.failed_payment_count >= MAX_PAYMENT_FAILURES:
                cancel_locked(s, p, now, "PAYMENT_FAILED", "PAYMENT_FAILED", 0, "SYSTEM")

    # ------------------------------------------------------------------ RefundProcessed
    async def on_refund_processed(
        self, event_id: uuid.UUID, refund_id: uuid.UUID, policy_id: uuid.UUID, amount: int
    ) -> None:
        async with self.sessions.begin() as s:
            if not await self._first_delivery(s, event_id, "RefundProcessed"):
                return
            if await s.get(PolicyRow, policy_id) is None:
                return
            await s.execute(
                insert(PolicyRefundRow)
                .values(refund_id=refund_id, policy_id=policy_id, amount=amount, processed_at=self.clock())
                .on_conflict_do_nothing()
            )

    # ------------------------------------------------------------------ schedulers (BR-12)
    async def cancel_unpaid(self) -> int:
        """PENDING_PAYMENT past paymentDueBy → CANCELLED (UNPAID_TIMEOUT, refund 0)."""
        now = self.clock()
        async with self.sessions.begin() as s:
            rows = (
                await s.scalars(
                    select(PolicyRow)
                    .where(PolicyRow.status == "PENDING_PAYMENT", PolicyRow.payment_due_by < now)
                    .order_by(PolicyRow.payment_due_by)
                    .limit(100)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for p in rows:
                cancel_locked(s, p, now, "UNPAID_TIMEOUT", "UNPAID_TIMEOUT", 0, "SYSTEM")
        return len(rows)

    async def send_renewal_reminders(self) -> int:
        """30/7/1 days before expiry, at most once per (policy, offset) — the reminder PK dedupes."""
        now = self.clock()
        today = now.date()
        sent = 0
        async with self.sessions.begin() as s:
            for days in REMINDER_OFFSETS:
                rows = (
                    await s.scalars(
                        select(PolicyRow).where(
                            PolicyRow.status == "ACTIVE", PolicyRow.end_date == today + timedelta(days=days)
                        )
                    )
                ).all()
                for p in rows:
                    inserted = await s.execute(
                        insert(RenewalReminderRow)
                        .values(policy_id=p.id, days_before=days, sent_on=today)
                        .on_conflict_do_nothing()
                    )
                    if inserted.rowcount:  # type: ignore[attr-defined]
                        add_event(
                            s,
                            now,
                            "PolicyRenewalDue",
                            "policy.renewal_due",
                            p.id,
                            {
                                "policyId": str(p.id),
                                "policyNumber": p.policy_number,
                                "customerId": str(p.customer_id),
                                "planName": p.plan_name,
                                "endDate": p.end_date.isoformat() if p.end_date else None,
                                "daysUntilExpiry": days,
                            },
                        )
                        sent += 1
        return sent

    async def expire_policies(self) -> int:
        """ACTIVE with endDate + grace < today → EXPIRED (no event in the contract)."""
        now = self.clock()
        cutoff = now.date() - timedelta(days=self.grace_days)
        async with self.sessions.begin() as s:
            rows = (
                await s.scalars(
                    select(PolicyRow)
                    .where(PolicyRow.status == "ACTIVE", PolicyRow.end_date < cutoff)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for p in rows:
                rules.require_transition(p.status, "EXPIRED")
                p.status = "EXPIRED"
                p.updated_at = now
        return len(rows)

    async def generate_missing_documents(self) -> int:
        async with self.sessions() as s:
            ids = (
                await s.scalars(
                    select(PolicyRow.id).where(
                        PolicyRow.status == "ACTIVE", PolicyRow.document_path.is_(None)
                    )
                )
            ).all()
        for pid in ids:
            await self.generate_document(pid)
        return len(ids)
