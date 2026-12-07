"""Payment and refund use cases (BR-1..BR-12). Authorization lives here, not in routers.

Money-moving flow: TX1 insert PENDING (idempotency + one-live-payment-per-policy enforced by unique
indexes) → gateway call outside any transaction → TX2 finalise status + outbox event.
"""

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core import errors
from app.core.errors import AppError
from app.core.security import Principal
from app.events.messaging import add_event
from app.models.tables import PaymentRow, ProcessedEventRow, RefundRow
from app.schemas.payment import PaymentRequest, RefundRequest
from app.services.clients import PolicyClient
from app.services.gateway import PaymentGateway, with_timeout

log = structlog.get_logger()


def utcnow() -> datetime:
    return datetime.now(UTC)


def request_hash(body: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON body (sorted keys, no whitespace) — BR-4."""
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _conflict(code: str, message: str) -> AppError:
    return AppError(409, code, message)


def _unprocessable(code: str, message: str) -> AppError:
    return AppError(422, code, message)


class PaymentService:
    def __init__(
        self,
        engine: AsyncEngine,
        policies: PolicyClient,
        gateway: PaymentGateway,
        gateway_timeout: float,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.policies = policies
        self.gateway = gateway
        self.gateway_timeout = gateway_timeout
        self.clock = clock

    # ------------------------------------------------------------------ views
    async def _refunded(self, s: AsyncSession, payment_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        if not payment_ids:
            return {}
        rows = await s.execute(
            select(RefundRow.payment_id, func.sum(RefundRow.amount))
            .where(RefundRow.payment_id.in_(payment_ids), RefundRow.status == "PROCESSED")
            .group_by(RefundRow.payment_id)
        )
        return {pid: int(total) for pid, total in rows.all()}

    @staticmethod
    def _view(p: PaymentRow, refunded: int) -> dict[str, Any]:
        return {
            "id": str(p.id),
            "policyId": str(p.policy_id),
            "customerId": str(p.customer_id),
            "amount": p.amount,
            "currency": p.currency,
            "method": p.method,
            "status": p.status,
            "gatewayRef": p.gateway_ref,
            "failureReason": p.failure_reason,
            "refundedAmount": refunded,
            "createdAt": p.created_at.isoformat(),
            "updatedAt": p.updated_at.isoformat(),
        }

    @staticmethod
    def _refund_view(r: RefundRow) -> dict[str, Any]:
        return {
            "id": str(r.id),
            "paymentId": str(r.payment_id),
            "amount": r.amount,
            "reason": r.reason,
            "status": r.status,
            "initiatedBy": r.initiated_by,
            "createdAt": r.created_at.isoformat(),
        }

    async def _payment_view(self, payment_id: uuid.UUID) -> dict[str, Any]:
        async with self.sessions() as s:
            p = await s.get(PaymentRow, payment_id)
            if p is None:
                raise errors.payment_not_found()
            return self._view(p, (await self._refunded(s, [p.id])).get(p.id, 0))

    # ------------------------------------------------------------------ pay (BR-1..BR-7)
    async def pay(
        self, req: PaymentRequest, key: uuid.UUID, caller: Principal
    ) -> tuple[dict[str, Any], bool]:
        """Returns (payment, replayed). replayed=True → 200 with the stored result, no new charge."""
        if caller.role != "CUSTOMER":
            raise errors.forbidden("Only the policy owner can pay")
        customer = uuid.UUID(caller.sub)
        body_hash = request_hash(req.model_dump(mode="json"))

        replay = await self._replay_payment(customer, key, body_hash)
        if replay is not None:
            return replay, True

        policy = await self.policies.get_policy(str(req.policyId))
        if policy.get("customerId") != caller.sub:
            raise errors.forbidden(
                "Only the policy owner can pay"
            )  # AC8: 403 for paying someone else's policy
        policy_id = uuid.UUID(str(policy["id"]))
        async with self.sessions() as s:
            already = await s.scalar(
                select(func.count()).where(
                    PaymentRow.policy_id == policy_id, PaymentRow.status == "SUCCEEDED"
                )
            )
        if already:
            raise _conflict("ALREADY_PAID", "This policy has already been paid")
        if policy.get("status") != "PENDING_PAYMENT":
            raise _conflict("POLICY_NOT_PAYABLE", "Policy is not awaiting payment")

        payment = await self._insert_pending(req, key, body_hash, policy, customer)
        if isinstance(payment, dict):  # lost a same-key race → replay
            return payment, True

        result = await with_timeout(
            self.gateway.charge(payment.amount, payment.currency, req.paymentToken), self.gateway_timeout
        )
        return await self._finalise_payment(payment.id, result.ok, result.ref, result.failure_reason), False

    async def _replay_payment(
        self, customer: uuid.UUID, key: uuid.UUID, body_hash: str
    ) -> dict[str, Any] | None:
        async with self.sessions() as s:
            existing = await s.scalar(
                select(PaymentRow).where(
                    PaymentRow.customer_id == customer, PaymentRow.idempotency_key == key
                )
            )
            if existing is None:
                return None
            if existing.request_hash != body_hash:
                raise _conflict(
                    "IDEMPOTENCY_MISMATCH", "Idempotency-Key was already used with a different request"
                )
            return self._view(existing, (await self._refunded(s, [existing.id])).get(existing.id, 0))

    async def _insert_pending(
        self, req: PaymentRequest, key: uuid.UUID, body_hash: str, policy: dict[str, Any], customer: uuid.UUID
    ) -> PaymentRow | dict[str, Any]:
        now = self.clock()
        policy_id = uuid.UUID(str(policy["id"]))
        agent = policy.get("agentId")
        try:
            async with self.sessions.begin() as s:
                attempts = await s.scalar(select(func.count()).where(PaymentRow.policy_id == policy_id))
                row = PaymentRow(
                    id=uuid.uuid4(),
                    policy_id=policy_id,
                    customer_id=customer,
                    agent_id=uuid.UUID(str(agent)) if agent else None,
                    amount=int(policy["premiumAmount"]),  # BR-1: from policy-service, never the client
                    currency=str(policy.get("currency") or "INR"),
                    method=req.method,
                    status="PENDING",
                    token_last4=req.paymentToken[-4:],  # BR-12: never store the token itself
                    attempt_number=int(attempts or 0) + 1,
                    idempotency_key=key,
                    request_hash=body_hash,
                    created_at=now,
                    updated_at=now,
                )
                s.add(row)
            return row
        except IntegrityError as e:
            if "ux_payments_customer_key" in str(e.orig):
                replay = await self._replay_payment(customer, key, body_hash)
                if replay is not None:
                    return replay
            raise _conflict(
                "ALREADY_PAID", "A payment for this policy is already in progress or succeeded"
            ) from e

    async def _finalise_payment(
        self, payment_id: uuid.UUID, ok: bool, ref: str | None, failure: str | None
    ) -> dict[str, Any]:
        now = self.clock()
        async with self.sessions.begin() as s:
            p = await s.get(PaymentRow, payment_id, with_for_update=True)
            if p is None:
                raise RuntimeError(f"payment {payment_id} disappeared while settling")
            p.status = "SUCCEEDED" if ok else "FAILED"
            p.gateway_ref = ref
            p.failure_reason = failure
            p.updated_at = now
            base = {
                "paymentId": str(p.id),
                "policyId": str(p.policy_id),
                "customerId": str(p.customer_id),
                "amount": p.amount,
                "currency": p.currency,
            }
            if ok:
                add_event(
                    s,
                    "PaymentSucceeded",
                    "payment.succeeded",
                    p.id,
                    {**base, "method": p.method, "gatewayRef": ref, "paidAt": now.isoformat()},
                    now,
                )
            else:
                add_event(
                    s,
                    "PaymentFailed",
                    "payment.failed",
                    p.id,
                    {**base, "failureReason": failure, "attemptNumber": p.attempt_number},
                    now,
                )
            view = self._view(p, 0)
        log.info("payment_processed", paymentId=str(payment_id), status=view["status"])
        return view

    # ------------------------------------------------------------------ reads (BR-11)
    def _check_visible(self, p: PaymentRow, caller: Principal) -> None:
        if caller.is_admin or (caller.role == "CUSTOMER" and str(p.customer_id) == caller.sub):
            return
        if caller.role == "AGENT" and p.agent_id is not None and str(p.agent_id) == caller.sub:
            return
        if caller.role == "CUSTOMER":
            raise errors.payment_not_found()  # constitution rule 6: never reveal another customer's payment
        raise errors.forbidden()

    async def get(self, payment_id: uuid.UUID, caller: Principal) -> dict[str, Any]:
        async with self.sessions() as s:
            p = await s.get(PaymentRow, payment_id)
            if p is None:
                raise errors.payment_not_found()
            self._check_visible(p, caller)
            return self._view(p, (await self._refunded(s, [p.id])).get(p.id, 0))

    async def list(
        self, caller: Principal, policy_id: uuid.UUID | None, status: str | None, page: int, size: int
    ) -> dict[str, Any]:
        conds = []
        if caller.role == "CUSTOMER":
            conds.append(PaymentRow.customer_id == uuid.UUID(caller.sub))
        elif caller.role == "AGENT":
            conds.append(PaymentRow.agent_id == uuid.UUID(caller.sub))
        if policy_id is not None:
            conds.append(PaymentRow.policy_id == policy_id)
        if status is not None:
            conds.append(PaymentRow.status == status)
        async with self.sessions() as s:
            total = await s.scalar(select(func.count()).select_from(PaymentRow).where(*conds))
            rows = (
                await s.scalars(
                    select(PaymentRow)
                    .where(*conds)
                    .order_by(PaymentRow.created_at.desc(), PaymentRow.id)
                    .offset(page * size)
                    .limit(size)
                )
            ).all()
            refunded = await self._refunded(s, [r.id for r in rows])
            items = [self._view(r, refunded.get(r.id, 0)) for r in rows]
        return {"items": items, "page": page, "size": size, "total": int(total or 0)}

    async def list_refunds(self, payment_id: uuid.UUID, caller: Principal) -> dict[str, Any]:
        async with self.sessions() as s:
            p = await s.get(PaymentRow, payment_id)
            if p is None:
                raise errors.payment_not_found()
            self._check_visible(p, caller)
            rows = (
                await s.scalars(
                    select(RefundRow).where(RefundRow.payment_id == payment_id).order_by(RefundRow.created_at)
                )
            ).all()
            return {"items": [self._refund_view(r) for r in rows]}

    # ------------------------------------------------------------------ refunds (BR-8..BR-10)
    async def create_refund(
        self, payment_id: uuid.UUID, req: RefundRequest, key: uuid.UUID, caller: Principal
    ) -> tuple[dict[str, Any], bool]:
        if not caller.is_admin:
            raise errors.forbidden("Only an ADMIN can issue refunds")
        body_hash = request_hash({"paymentId": str(payment_id), **req.model_dump(mode="json")})
        replay = await self._replay_refund(caller.sub, key, body_hash)
        if replay is not None:
            return replay, True
        try:
            refund = await self._reserve_refund(
                payment_id, req.amount, req.reason, caller.sub, key, body_hash
            )
        except IntegrityError:
            # lost a same-key race: the winner's row now exists
            replay = await self._replay_refund(caller.sub, key, body_hash)
            if replay is None:
                raise
            return replay, True
        return await self._process_refund(refund.id), False

    async def _replay_refund(self, initiator: str, key: uuid.UUID, body_hash: str) -> dict[str, Any] | None:
        async with self.sessions() as s:
            existing = await s.scalar(
                select(RefundRow).where(RefundRow.initiated_by == initiator, RefundRow.idempotency_key == key)
            )
            if existing is None:
                return None
            if existing.request_hash != body_hash:
                raise _conflict(
                    "IDEMPOTENCY_MISMATCH", "Idempotency-Key was already used with a different request"
                )
            return self._refund_view(existing)

    async def _reserve_refund(
        self,
        payment_id: uuid.UUID,
        amount: int,
        reason: str,
        initiator: str,
        key: uuid.UUID | None,
        body_hash: str | None,
        s: AsyncSession | None = None,
    ) -> RefundRow:
        """Balance check + insert under a row lock on the payment (BR-8)."""
        if s is None:
            async with self.sessions.begin() as own:
                return await self._reserve_refund(payment_id, amount, reason, initiator, key, body_hash, own)
        p = await s.get(PaymentRow, payment_id, with_for_update=True)
        if p is None:
            raise errors.payment_not_found()
        if p.status != "SUCCEEDED":
            raise _unprocessable("NOT_REFUNDABLE", "Only SUCCEEDED payments can be refunded")
        reserved = await s.scalar(
            select(func.coalesce(func.sum(RefundRow.amount), 0)).where(
                RefundRow.payment_id == payment_id, RefundRow.status.in_(("PENDING", "PROCESSED"))
            )
        )
        balance = p.amount - int(reserved or 0)
        if amount > balance:
            raise _unprocessable(
                "REFUND_EXCEEDS_BALANCE", f"Refund exceeds the refundable balance of {balance}"
            )
        now = self.clock()
        row = RefundRow(
            id=uuid.uuid4(),
            payment_id=payment_id,
            amount=amount,
            reason=reason,
            status="PENDING",
            initiated_by=initiator,
            idempotency_key=key,
            request_hash=body_hash,
            created_at=now,
            updated_at=now,
        )
        s.add(row)
        await s.flush()
        return row

    async def _process_refund(self, refund_id: uuid.UUID) -> dict[str, Any]:
        async with self.sessions() as s:
            r = await s.get(RefundRow, refund_id)
            p = await s.get(PaymentRow, r.payment_id) if r else None
            if r is None or p is None:
                raise RuntimeError(f"refund {refund_id} or its payment is missing")
            gateway_ref = p.gateway_ref or ""
        result = await with_timeout(self.gateway.refund(gateway_ref, r.amount), self.gateway_timeout)
        now = self.clock()
        async with self.sessions.begin() as s:
            r = await s.get(RefundRow, refund_id, with_for_update=True)
            if r is None:
                raise RuntimeError(f"refund {refund_id} disappeared while settling")
            r.status = "PROCESSED" if result.ok else "FAILED"
            r.gateway_ref = result.ref
            r.updated_at = now
            if result.ok:
                add_event(
                    s,
                    "RefundProcessed",
                    "payment.refund_processed",
                    r.id,
                    {
                        "refundId": str(r.id),
                        "paymentId": str(p.id),
                        "policyId": str(p.policy_id),
                        "customerId": str(p.customer_id),
                        "amount": r.amount,
                        "currency": p.currency,
                        "reason": r.reason,
                    },
                    now,
                )
            view = self._refund_view(r)
        log.info("refund_processed", refundId=str(refund_id), status=view["status"])
        return view

    # ------------------------------------------------------------------ PolicyCancelled consumer (BR-9)
    async def on_policy_cancelled(self, envelope: dict[str, Any]) -> None:
        event_id = uuid.UUID(str(envelope["eventId"]))
        data = envelope.get("data", {})
        policy_id = uuid.UUID(str(data["policyId"]))
        requested = int(data.get("refundAmount") or 0)
        refund_id: uuid.UUID | None = None
        async with self.sessions.begin() as s:
            # dedupe on eventId inside the same transaction as the refund reservation
            seen = await s.get(ProcessedEventRow, event_id)
            if seen is not None:
                log.info("duplicate_event_ignored", eventId=str(event_id))
                return
            s.add(
                ProcessedEventRow(event_id=event_id, event_type="PolicyCancelled", processed_at=self.clock())
            )
            await s.flush()
            if requested <= 0:
                return
            payment = await s.scalar(
                select(PaymentRow).where(PaymentRow.policy_id == policy_id, PaymentRow.status == "SUCCEEDED")
            )
            if payment is None:
                log.warning("cancelled_policy_without_payment", policyId=str(policy_id))
                return
            reserved = await s.scalar(
                select(func.coalesce(func.sum(RefundRow.amount), 0)).where(
                    RefundRow.payment_id == payment.id, RefundRow.status.in_(("PENDING", "PROCESSED"))
                )
            )
            amount = min(requested, payment.amount - int(reserved or 0))
            if amount <= 0:
                return
            refund = await self._reserve_refund(
                payment.id,
                amount,
                f"Policy cancelled: {data.get('reason', 'UNKNOWN')}",
                "SYSTEM",
                None,
                None,
                s,
            )
            refund_id = refund.id
        if refund_id is not None:
            await self._process_refund(refund_id)
