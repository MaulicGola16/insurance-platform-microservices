"""Quote use cases with ownership rules (BR-6..BR-12). Authorization lives here, not in routers."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from app.core import errors
from app.core.security import Principal
from app.schemas.quote import QuoteRequest
from app.services.clients import AuthClient, CatalogClient
from app.services.pricing import PricingInput, calculate
from app.services.quote_store import QuoteStore

log = structlog.get_logger()


def utcnow() -> datetime:
    return datetime.now(UTC)


class QuoteService:
    def __init__(
        self,
        store: QuoteStore,
        catalog: CatalogClient,
        auth: AuthClient,
        quote_ttl_seconds: int,
        saved_ttl_days: int,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.store = store
        self.catalog = catalog
        self.auth = auth
        self.quote_ttl = quote_ttl_seconds
        self.saved_ttl = timedelta(days=saved_ttl_days)
        self.clock = clock

    # ---------- create (BR-1..BR-6, BR-9) ----------
    async def create(self, req: QuoteRequest, caller: Principal | None) -> dict[str, Any]:
        customer_id: str | None = None
        agent_id: str | None = None
        if req.customerId is not None:
            if caller is None or caller.role != "AGENT":
                raise errors.forbidden("Only an AGENT may quote on behalf of a customer")
            if not await self.auth.is_assigned(str(req.customerId), caller.token):
                raise errors.forbidden("Customer is not assigned to this agent")
            customer_id, agent_id = str(req.customerId), caller.sub
        elif caller is not None and caller.role == "CUSTOMER":
            customer_id = caller.sub
        elif caller is not None and caller.role == "AGENT":
            agent_id = caller.sub

        plan = await self.catalog.get_plan(str(req.planId))
        breakdown = calculate(
            plan,
            PricingInput(req.sumInsured, req.termMonths, req.age, req.vehicleAgeYears, list(req.addOns)),
        )
        now = self.clock()
        quote = {
            "id": str(uuid.uuid4()),
            "customerId": customer_id,
            "createdByAgentId": agent_id,
            "productId": plan["productId"],
            "productType": plan["productType"],
            "planId": plan["planId"],
            "planName": plan["name"],
            "premiumRuleVersion": plan["premiumRule"]["version"],
            "inputs": req.model_dump(mode="json", exclude_none=True),
            "breakdown": breakdown,
            "totalPremium": breakdown["total"],
            "currency": "INR",
            "status": "ACTIVE",
            "expiresAt": (now + timedelta(seconds=self.quote_ttl)).isoformat(),
            "createdAt": now.isoformat(),
        }
        await self.store.put_active(quote, self.quote_ttl)
        log.info("quotes_created", quoteId=quote["id"], planId=quote["planId"], total=quote["totalPremium"])
        return quote

    # ---------- read (BR-8) ----------
    async def _find(self, quote_id: uuid.UUID) -> dict[str, Any] | None:
        quote = await self.store.get_active(quote_id)
        if quote is None:
            quote = await self.store.get_saved(quote_id)
            if (
                quote
                and quote["status"] == "SAVED"
                and datetime.fromisoformat(quote["expiresAt"]) <= self.clock()
            ):
                return None  # expired saved quotes behave as gone
            if quote and quote["status"] == "EXPIRED":
                return None
        return quote

    async def _authorize_read(self, quote: dict[str, Any], caller: Principal | None) -> None:
        owner = quote.get("customerId")
        if owner is None or (caller is not None and (caller.is_admin or caller.sub == owner)):
            return
        if caller is not None and caller.role == "AGENT":
            if quote.get("createdByAgentId") == caller.sub or await self.auth.is_assigned(
                owner, caller.token
            ):
                return
            raise errors.forbidden()
        # constitution rule 6: another customer's resource by id → 404, never reveal existence
        raise errors.quote_not_found()

    async def get(self, quote_id: uuid.UUID, caller: Principal | None) -> dict[str, Any]:
        quote = await self._find(quote_id)
        if quote is None:
            raise errors.quote_not_found()
        await self._authorize_read(quote, caller)
        return quote

    async def list_saved(self, caller: Principal, customer_id: uuid.UUID | None) -> list[dict[str, Any]]:
        now = self.clock()
        if caller.role == "CUSTOMER":
            if customer_id is not None and str(customer_id) != caller.sub:
                raise errors.forbidden()
            return await self.store.list_saved(now, customer_id=uuid.UUID(caller.sub))
        if caller.role == "AGENT":
            if customer_id is None:
                return await self.store.list_saved(now, agent_id=uuid.UUID(caller.sub))
            if not await self.auth.is_assigned(str(customer_id), caller.token):
                raise errors.forbidden("Customer is not assigned to this agent")
            return await self.store.list_saved(now, customer_id=customer_id)
        if caller.is_admin:
            return await self.store.list_saved(now, customer_id=customer_id)
        raise errors.forbidden()

    # ---------- save (BR-7) ----------
    async def save(self, quote_id: uuid.UUID, caller: Principal) -> dict[str, Any]:
        if caller.role not in ("CUSTOMER", "AGENT"):
            raise errors.forbidden("Only customers and agents can save quotes")
        active = await self.store.get_active(quote_id)
        if active is None:
            saved = await self._find(quote_id)
            if saved is None:
                raise errors.quote_not_found()
            await self._authorize_read(saved, caller)
            if saved["status"] == "USED":
                raise errors.quote_used()
            return saved  # already saved: idempotent no-op
        if active["status"] != "ACTIVE":
            raise errors.quote_used()

        owner = active.get("customerId")
        if owner is None:
            if caller.role != "CUSTOMER":
                raise errors.forbidden("An agent can only save quotes created for a customer")
            active["customerId"] = caller.sub  # bind anonymous quote to the caller
        else:
            await self._authorize_read(active, caller)

        now = self.clock()
        saved = await self.store.insert_saved(active, now + self.saved_ttl, now)
        await self.store.delete_active(quote_id)
        log.info("quotes_saved", quoteId=str(quote_id))
        return saved

    # ---------- delete (BR-12) ----------
    async def delete(self, quote_id: uuid.UUID, caller: Principal) -> None:
        quote = await self._find(quote_id)
        if quote is None or quote["status"] != "SAVED":
            raise errors.quote_not_found()
        if quote["customerId"] != caller.sub:
            raise errors.quote_not_found() if caller.role == "CUSTOMER" else errors.forbidden()
        if not await self.store.delete_saved(quote_id):
            raise errors.quote_not_found()

    # ---------- compare (BR-11) ----------
    async def compare(self, ids: list[uuid.UUID], caller: Principal | None) -> dict[str, Any]:
        if len(set(ids)) != len(ids):
            raise errors.validation("quoteIds", "quote ids must be distinct")
        quotes = [await self.get(i, caller) for i in ids]
        by_created = sorted(quotes, key=lambda q: q["createdAt"])  # stable tie-break: earliest first
        cheapest = min(by_created, key=lambda q: q["totalPremium"])
        highest_si = max(by_created, key=lambda q: q["inputs"]["sumInsured"])
        return {
            "quotes": quotes,
            "cheapestQuoteId": cheapest["id"],
            "highestSumInsuredQuoteId": highest_si["id"],
        }

    # ---------- consume (BR-10) ----------
    async def consume(self, quote_id: uuid.UUID, buyer: uuid.UUID) -> dict[str, Any]:
        outcome = await self.store.consume_active(quote_id, buyer)
        if outcome == "OK":
            quote = await self.store.get_active(quote_id)
            if quote is None:  # key expired between the script and the read
                raise errors.quote_expired()
            log.info("quotes_consumed", quoteId=str(quote_id), source="redis")
            return quote
        if outcome == "USED":
            raise errors.quote_used()
        if outcome == "FORBIDDEN":
            raise errors.forbidden("Quote belongs to another customer")

        now = self.clock()
        consumed = await self.store.consume_saved(quote_id, buyer, now)
        if consumed is not None:
            log.info("quotes_consumed", quoteId=str(quote_id), source="postgres")
            return consumed
        existing = await self.store.get_saved(quote_id)  # classify why the conditional update matched nothing
        if existing is None or existing["status"] == "EXPIRED":
            raise errors.quote_expired()
        if existing["status"] == "USED":
            raise errors.quote_used()
        if existing["customerId"] != str(buyer):
            raise errors.forbidden("Quote belongs to another customer")
        raise errors.quote_expired()

    async def expire_saved(self) -> int:
        return await self.store.expire_saved(self.clock())
