"""Quote persistence (T-06): ACTIVE quotes in Redis (TTL), SAVED/USED quotes in PostgreSQL.

Redis layout — hash `quote:{id}`:
    data        JSON of the quote without status/customerId
    status      ACTIVE | USED
    customerId  uuid or "" (anonymous)
Keeping status/customerId as separate fields lets the consume Lua script update them atomically
without (de)serialising JSON inside Redis.
"""

import json
import uuid
from datetime import datetime
from typing import Any, Literal

from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.models.quote import QuoteRow

ConsumeOutcome = Literal["OK", "NOT_FOUND", "USED", "FORBIDDEN"]
_OUTCOMES: dict[str, ConsumeOutcome] = {
    "OK": "OK",
    "NOT_FOUND": "NOT_FOUND",
    "USED": "USED",
    "FORBIDDEN": "FORBIDDEN",
}

# BR-10: check + mark USED + bind buyer in one atomic step.
_CONSUME_LUA = """
local status = redis.call('HGET', KEYS[1], 'status')
if not status then return 'NOT_FOUND' end
if status ~= 'ACTIVE' then return 'USED' end
local owner = redis.call('HGET', KEYS[1], 'customerId')
if owner ~= '' and owner ~= ARGV[1] then return 'FORBIDDEN' end
redis.call('HSET', KEYS[1], 'status', 'USED', 'customerId', ARGV[1])
return 'OK'
"""


def _key(quote_id: uuid.UUID | str) -> str:
    return f"quote:{quote_id}"


class QuoteStore:
    def __init__(self, redis: Redis, engine: AsyncEngine) -> None:
        self.redis = redis
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        self._consume = redis.register_script(_CONSUME_LUA)

    # ---------- Redis (ACTIVE quotes) ----------
    async def put_active(self, quote: dict[str, Any], ttl_seconds: int) -> None:
        data = {k: v for k, v in quote.items() if k not in ("status", "customerId")}
        key = _key(quote["id"])
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.hset(
                key,
                mapping={
                    "data": json.dumps(data),
                    "status": quote["status"],
                    "customerId": quote["customerId"] or "",
                },
            )
            pipe.expire(key, ttl_seconds)
            await pipe.execute()

    async def get_active(self, quote_id: uuid.UUID) -> dict[str, Any] | None:
        raw = await self.redis.hgetall(_key(quote_id))
        if not raw:
            return None
        decoded = {
            k.decode() if isinstance(k, bytes) else k: v.decode() if isinstance(v, bytes) else v
            for k, v in raw.items()
        }
        quote: dict[str, Any] = json.loads(decoded["data"])
        quote["status"] = decoded["status"]
        quote["customerId"] = decoded["customerId"] or None
        return quote

    async def delete_active(self, quote_id: uuid.UUID) -> None:
        await self.redis.delete(_key(quote_id))

    async def consume_active(self, quote_id: uuid.UUID, buyer: uuid.UUID) -> ConsumeOutcome:
        result = await self._consume(keys=[_key(quote_id)], args=[str(buyer)])
        outcome = result.decode() if isinstance(result, bytes) else str(result)
        if outcome not in _OUTCOMES:
            raise RuntimeError(f"unexpected consume outcome {outcome!r}")
        return _OUTCOMES[outcome]

    # ---------- PostgreSQL (SAVED / USED quotes) ----------
    async def insert_saved(
        self, quote: dict[str, Any], expires_at: datetime, now: datetime
    ) -> dict[str, Any]:
        row = QuoteRow(
            id=uuid.UUID(str(quote["id"])),
            customer_id=uuid.UUID(str(quote["customerId"])),
            created_by_agent_id=_uuid_or_none(quote.get("createdByAgentId")),
            product_id=quote["productId"],
            product_type=quote["productType"],
            plan_id=uuid.UUID(str(quote["planId"])),
            plan_name=quote["planName"],
            premium_rule_version=quote["premiumRuleVersion"],
            inputs=quote["inputs"],
            breakdown=quote["breakdown"],
            total_premium=quote["totalPremium"],
            currency=quote.get("currency", "INR"),
            status="SAVED",
            expires_at=expires_at,
            created_at=datetime.fromisoformat(str(quote["createdAt"])),
            updated_at=now,
        )
        async with self.sessions.begin() as s:
            s.add(row)
        return _row_to_quote(row)

    async def get_saved(self, quote_id: uuid.UUID) -> dict[str, Any] | None:
        async with self.sessions() as s:
            row = await s.get(QuoteRow, quote_id)
            return _row_to_quote(row) if row else None

    async def list_saved(
        self, now: datetime, customer_id: uuid.UUID | None = None, agent_id: uuid.UUID | None = None
    ) -> list[dict[str, Any]]:
        stmt = select(QuoteRow).where(QuoteRow.status == "SAVED", QuoteRow.expires_at > now)
        if customer_id is not None:
            stmt = stmt.where(QuoteRow.customer_id == customer_id)
        if agent_id is not None:
            stmt = stmt.where(QuoteRow.created_by_agent_id == agent_id)
        stmt = stmt.order_by(QuoteRow.created_at.desc()).limit(100)
        async with self.sessions() as s:
            return [_row_to_quote(r) for r in (await s.scalars(stmt)).all()]

    async def delete_saved(self, quote_id: uuid.UUID) -> bool:
        async with self.sessions.begin() as s:
            row = await s.get(QuoteRow, quote_id)
            if row is None or row.status != "SAVED":
                return False
            await s.delete(row)
            return True

    async def consume_saved(
        self, quote_id: uuid.UUID, buyer: uuid.UUID, now: datetime
    ) -> dict[str, Any] | None:
        """Conditional UPDATE … RETURNING: only one concurrent caller can win (BR-10)."""
        stmt = (
            update(QuoteRow)
            .where(
                QuoteRow.id == quote_id,
                QuoteRow.status == "SAVED",
                QuoteRow.expires_at > now,
                QuoteRow.customer_id == buyer,
            )
            .values(status="USED", updated_at=now)
            .returning(QuoteRow)
        )
        async with self.sessions.begin() as s:
            row = (await s.execute(stmt)).scalar_one_or_none()
            return _row_to_quote(row) if row else None

    async def expire_saved(self, now: datetime) -> int:
        """Housekeeping (T-17): mark SAVED quotes past expiry as EXPIRED."""
        stmt = (
            update(QuoteRow)
            .where(QuoteRow.status == "SAVED", QuoteRow.expires_at <= now)
            .values(status="EXPIRED", updated_at=now)
        )
        async with self.sessions.begin() as s:
            result = await s.execute(stmt)
            return int(result.rowcount)  # type: ignore[attr-defined]


def _uuid_or_none(v: Any) -> uuid.UUID | None:
    return uuid.UUID(str(v)) if v else None


def _row_to_quote(row: QuoteRow) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "customerId": str(row.customer_id),
        "createdByAgentId": str(row.created_by_agent_id) if row.created_by_agent_id else None,
        "productId": row.product_id,
        "productType": row.product_type,
        "planId": str(row.plan_id),
        "planName": row.plan_name,
        "premiumRuleVersion": row.premium_rule_version,
        "inputs": row.inputs,
        "breakdown": row.breakdown,
        "totalPremium": row.total_premium,
        "currency": row.currency,
        "status": row.status,
        "expiresAt": row.expires_at.isoformat(),
        "createdAt": row.created_at.isoformat(),
    }
