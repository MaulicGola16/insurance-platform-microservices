"""Customer-facing use cases (BR-1..BR-4, BR-10, BR-11, BR-13, BR-14). Authorization lives here."""

import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import errors
from app.core.errors import AppError
from app.core.security import Principal
from app.events.bus import add_event
from app.models.policy import PolicyRow
from app.schemas.policy import Policy, PurchaseRequest
from app.services import rules
from app.services.clients import Clients, QuoteData
from app.services.documents import DocumentStore

log = structlog.get_logger()
LIVE = ("PENDING_PAYMENT", "ACTIVE")


def check_visible(p: PolicyRow, caller: Principal) -> None:
    """BR-13 + constitution rule 6: a customer asking for someone else's policy gets 404, staff get 403."""
    if caller.role == "ADMIN":
        return
    if caller.role == "CUSTOMER":
        if str(p.customer_id) == caller.sub:
            return
        raise errors.policy_not_found()
    if caller.role == "AGENT" and p.agent_id is not None and str(p.agent_id) == caller.sub:
        return
    raise errors.forbidden("You are not allowed to access this policy")


def cancel_locked(
    s: AsyncSession,
    p: PolicyRow,
    now: datetime,
    reason_code: str,
    reason_text: str | None,
    refund: int,
    cancelled_by: str,
) -> None:
    """Shared by user cancellation, unpaid timeout and payment failures. Caller holds the row lock."""
    rules.require_transition(p.status, "CANCELLED")
    previous = p.status
    p.status = "CANCELLED"
    p.cancellation_reason = reason_text or reason_code
    p.cancelled_at = now
    p.updated_at = now
    add_event(
        s,
        now,
        "PolicyCancelled",
        "policy.cancelled",
        p.id,
        {
            "policyId": str(p.id),
            "policyNumber": p.policy_number,
            "customerId": str(p.customer_id),
            "previousStatus": previous,
            "reason": reason_code,
            "refundAmount": refund,
            "cancelledBy": cancelled_by,
        },
    )
    log.info("policy_cancelled", policyId=str(p.id), reason=reason_code, refund=refund)


class PolicyService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        clients: Clients,
        documents: DocumentStore,
        unpaid_timeout_hours: int,
        grace_days: int,
        clock: Callable[[], datetime],
    ) -> None:
        self.sessions = sessions
        self.clients = clients
        self.documents = documents
        self.unpaid_timeout = timedelta(hours=unpaid_timeout_hours)
        self.grace_days = grace_days
        self.clock = clock

    def today(self) -> date:
        return self.clock().date()

    # ------------------------------------------------------------------ purchase (BR-1..BR-4)
    async def purchase(self, req: PurchaseRequest, caller: Principal) -> Policy:
        buyer = await self._resolve_buyer(req.customerId, caller)
        # Pre-checks before the quote is consumed (consuming is irreversible): BR-3 nominee, BR-16 eligibility
        peek: QuoteData | None = None
        try:
            peek = await self.clients.get_quote(str(req.quoteId), caller.token)
        except AppError as e:
            if e.code == "DEPENDENCY_UNAVAILABLE":
                raise
            # not readable with the caller's token: let consume produce the authoritative error
        if peek is not None:
            if peek.product_type == "LIFE" and req.nominee is None:
                raise errors.validation("nominee", "required for LIFE products")
            await self._check_eligibility(buyer, peek)
        quote = await self.clients.consume_quote(str(req.quoteId), buyer)
        if quote.product_type == "LIFE" and req.nominee is None:
            raise errors.validation("nominee", "required for LIFE products")
        if peek is None:
            await self._check_eligibility(buyer, quote)
        agent_id = caller.sub if caller.role == "AGENT" else caller.agent_id
        async with self.sessions.begin() as s:
            p = self._new_policy(
                s,
                quote,
                buyer,
                agent_id,
                req.nominee.name if req.nominee else None,
                req.nominee.relationship if req.nominee else None,
                None,
            )
        log.info("policy_purchased", policyId=str(p.id), quoteId=quote.id)
        return Policy.of(p)

    async def _check_eligibility(self, customer_id: str, quote: QuoteData) -> None:
        """BR-16 (ADR-0008): cover above the KYC-free limit needs verified KYC (and income for high cover)."""
        result = await self.clients.eligibility(customer_id, quote)
        if not result.get("eligible", False):
            reasons = [r for r in result.get("reasons", []) if isinstance(r, dict)]
            raise AppError(
                422,
                "NOT_ELIGIBLE",
                "; ".join(str(r.get("message", "")) for r in reasons) or "Not eligible for this cover",
                [{"field": str(r.get("code", "")), "issue": str(r.get("message", ""))} for r in reasons],
            )

    async def _resolve_buyer(self, requested: uuid.UUID | None, caller: Principal) -> str:
        if caller.role == "CUSTOMER":
            if requested is not None and str(requested) != caller.sub:
                raise errors.forbidden("Customers can only buy for themselves")
            return caller.sub
        if caller.role == "AGENT":
            if requested is None:
                raise errors.validation("customerId", "required when an AGENT buys")
            if not await self.clients.is_assigned(str(requested), caller.token):
                raise errors.forbidden("Customer is not assigned to this agent")
            return str(requested)
        raise errors.forbidden("Only customers and agents can buy policies")

    def _new_policy(
        self,
        s: AsyncSession,
        q: QuoteData,
        customer_id: str,
        agent_id: str | None,
        nominee_name: str | None,
        nominee_relationship: str | None,
        previous_id: uuid.UUID | None,
    ) -> PolicyRow:
        now = self.clock()
        p = PolicyRow(
            id=uuid.uuid4(),
            customer_id=uuid.UUID(customer_id),
            agent_id=uuid.UUID(agent_id) if agent_id else None,
            quote_id=uuid.UUID(q.id),
            product_type=q.product_type,
            product_id=q.product_id,
            plan_id=uuid.UUID(q.plan_id),
            plan_name=q.plan_name,
            sum_insured=q.sum_insured,
            premium_amount=q.total_premium,
            currency=q.currency,
            term_months=q.term_months,
            status="PENDING_PAYMENT",
            previous_policy_id=previous_id,
            nominee_name=nominee_name,
            nominee_relationship=nominee_relationship,
            failed_payment_count=0,
            payment_due_by=now + self.unpaid_timeout,
            created_at=now,
            updated_at=now,
        )
        s.add(p)
        add_event(
            s,
            now,
            "PolicyPurchased",
            "policy.purchased",
            p.id,
            {
                "policyId": str(p.id),
                "customerId": customer_id,
                "agentId": agent_id,
                "quoteId": q.id,
                "productType": q.product_type,
                "planId": q.plan_id,
                "planName": q.plan_name,
                "sumInsured": q.sum_insured,
                "premiumAmount": q.total_premium,
                "currency": q.currency,
                "paymentDueBy": p.payment_due_by.isoformat(),
            },
        )
        return p

    # ------------------------------------------------------------------ reads (BR-13)
    async def list(
        self,
        caller: Principal,
        status: str | None,
        customer_id: uuid.UUID | None,
        product_type: str | None,
        page: int,
        size: int,
    ) -> dict[str, Any]:
        stmt = select(PolicyRow)
        if caller.role == "CUSTOMER":
            stmt = stmt.where(PolicyRow.customer_id == uuid.UUID(caller.sub))  # never anyone else's
        elif caller.role == "AGENT":
            stmt = stmt.where(PolicyRow.agent_id == uuid.UUID(caller.sub))
        if customer_id is not None:
            stmt = stmt.where(PolicyRow.customer_id == customer_id)
        if status is not None:
            stmt = stmt.where(PolicyRow.status == status)
        if product_type is not None:
            stmt = stmt.where(PolicyRow.product_type == product_type)
        async with self.sessions() as s:
            total = await s.scalar(select(func.count()).select_from(stmt.subquery()))
            rows = (
                await s.scalars(stmt.order_by(PolicyRow.created_at.desc()).offset(page * size).limit(size))
            ).all()
        return {"items": [Policy.of(r) for r in rows], "page": page, "size": size, "total": total or 0}

    async def _load_visible(self, s: AsyncSession, policy_id: uuid.UUID, caller: Principal) -> PolicyRow:
        p = await s.get(PolicyRow, policy_id)
        if p is None:
            raise errors.policy_not_found()
        check_visible(p, caller)
        return p

    async def get(self, policy_id: uuid.UUID, caller: Principal) -> Policy:
        async with self.sessions() as s:
            return Policy.of(await self._load_visible(s, policy_id, caller))

    async def internal_get(self, policy_id: uuid.UUID) -> Policy:
        async with self.sessions() as s:
            p = await s.get(PolicyRow, policy_id)
            if p is None:
                raise errors.policy_not_found()
            return Policy.of(p)

    async def document(self, policy_id: uuid.UUID, caller: Principal) -> tuple[str, bytes]:
        """BR-14: ACTIVE/EXPIRED only; 409 DOCUMENT_NOT_READY until the PDF exists."""
        async with self.sessions() as s:
            p = await self._load_visible(s, policy_id, caller)
        not_ready = AppError(409, "DOCUMENT_NOT_READY", "The policy document is not available yet")
        if p.status not in ("ACTIVE", "EXPIRED") or not p.document_path or not p.policy_number:
            raise not_ready
        data = await self.documents.read_or_render(p)
        if data is None:
            raise not_ready
        return p.policy_number, data

    # ------------------------------------------------------------------ renewal (BR-10)
    async def renew(self, policy_id: uuid.UUID, quote_id: uuid.UUID, caller: Principal) -> Policy:
        async with self.sessions() as s:
            previous = await self._load_visible(s, policy_id, caller)
            if caller.role == "ADMIN":
                raise errors.forbidden("ADMIN cannot buy policies")
            live_renewal = await s.scalar(
                select(func.count()).where(
                    PolicyRow.previous_policy_id == previous.id, PolicyRow.status.in_(LIVE)
                )
            )
        if (
            previous.status != "ACTIVE"
            or previous.end_date is None
            or not rules.in_renewal_window(previous.end_date, self.today(), self.grace_days)
            or live_renewal
        ):
            raise AppError(
                422, "NOT_RENEWABLE", "Policy is outside its renewal window or already has a renewal"
            )
        check = await self.clients.get_quote(str(quote_id), caller.token)
        if check.plan_id != str(previous.plan_id):
            raise AppError(422, "PLAN_MISMATCH", "Renewal quote must be for the same plan")
        if check.sum_insured > previous.sum_insured:  # same or lower cover renews without a new check
            await self._check_eligibility(str(previous.customer_id), check)
        quote = await self.clients.consume_quote(str(quote_id), str(previous.customer_id))
        try:
            async with self.sessions.begin() as s:
                renewal = self._new_policy(
                    s,
                    quote,
                    str(previous.customer_id),
                    str(previous.agent_id) if previous.agent_id else None,
                    previous.nominee_name,
                    previous.nominee_relationship,
                    previous.id,
                )
        except IntegrityError as e:  # concurrent second renewal hit the partial unique index
            raise AppError(422, "NOT_RENEWABLE", "Policy already has a pending renewal") from e
        log.info("policy_renewal_created", policyId=str(renewal.id), previous=str(previous.id))
        return Policy.of(renewal)

    # ------------------------------------------------------------------ cancellation (BR-11)
    async def cancel(self, policy_id: uuid.UUID, reason: str, caller: Principal) -> Policy:
        async with self.sessions.begin() as s:
            p = await s.get(PolicyRow, policy_id, with_for_update=True)
            if p is None:
                raise errors.policy_not_found()
            check_visible(p, caller)
            if caller.role not in ("ADMIN", "CUSTOMER"):
                raise errors.forbidden("Only the policy owner or an ADMIN can cancel")
            refund = 0
            if p.status == "ACTIVE" and p.start_date and p.end_date:
                refund = rules.pro_rata_refund(p.premium_amount, p.start_date, p.end_date, self.today())
            code = "ADMIN" if caller.role == "ADMIN" else "CUSTOMER_REQUEST"
            cancel_locked(s, p, self.clock(), code, reason, refund, caller.sub)
        return Policy.of(p)
