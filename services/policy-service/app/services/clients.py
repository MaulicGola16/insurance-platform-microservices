"""Outbound calls to auth-service, quote-service and kyc-service (plan.md "Integrations"). 2 s timeouts."""

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx
import structlog

from app.core import errors
from app.core.errors import AppError
from app.core.logging import correlation_id_var

log = structlog.get_logger()


@dataclass(frozen=True)
class QuoteData:
    """The subset of quote-service's Quote that policy-service snapshots (BR-1)."""

    id: str
    customer_id: str | None
    product_id: str
    product_type: str
    plan_id: str
    plan_name: str
    sum_insured: int
    term_months: int
    total_premium: int
    currency: str
    age: int | None = None  # quoted age (age-rated products)

    @classmethod
    def of(cls, q: dict[str, Any]) -> "QuoteData":
        return cls(
            id=q["id"],
            customer_id=q.get("customerId"),
            product_id=q["productId"],
            product_type=q["productType"],
            plan_id=q["planId"],
            plan_name=q["planName"],
            sum_insured=int(q["inputs"]["sumInsured"]),
            term_months=int(q["inputs"]["termMonths"]),
            total_premium=int(q["totalPremium"]),
            currency=q.get("currency", "INR"),
            age=q["inputs"].get("age") if isinstance(q["inputs"].get("age"), int) else None,
        )


def _quote_error(status: int) -> AppError:
    if status == 404:
        return AppError(404, "QUOTE_EXPIRED", "Quote not found or expired")
    if status == 409:
        return AppError(409, "QUOTE_USED", "Quote has already been used")
    if status == 403:
        return errors.forbidden("Quote belongs to another customer")
    return errors.dependency_unavailable("quote-service")


class Clients:
    def __init__(
        self,
        http: httpx.AsyncClient,
        auth_url: str,
        quote_url: str,
        client_id: str,
        client_secret: str,
        kyc_url: str = "",
    ) -> None:
        self.http = http
        self.auth_url = auth_url.rstrip("/")
        self.quote_url = quote_url.rstrip("/")
        self.kyc_url = kyc_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self._token: str | None = None
        self._token_expiry = 0.0
        self._lock = asyncio.Lock()

    def _headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "X-Correlation-Id": correlation_id_var.get()}

    async def service_token(self) -> str:
        """Client-credentials SERVICE token, cached until 30 s before expiry; 2 retries on errors."""
        async with self._lock:
            if self._token and time.monotonic() < self._token_expiry - 30:
                return self._token
            for attempt in range(3):
                try:
                    resp = await self.http.post(
                        f"{self.auth_url}/internal/token",
                        json={"clientId": self.client_id, "clientSecret": self.client_secret},
                    )
                    break
                except httpx.HTTPError:
                    if attempt == 2:
                        raise errors.dependency_unavailable("auth-service") from None
                    await asyncio.sleep(0.2 * (attempt + 1))
            if resp.status_code != 200:
                log.error("service_token_failed", status=resp.status_code)
                raise errors.dependency_unavailable("auth-service")
            body = resp.json()
            self._token = str(body["accessToken"])
            self._token_expiry = time.monotonic() + float(body.get("expiresIn", 300))
            return self._token

    async def consume_quote(self, quote_id: str, buyer: str) -> QuoteData:
        """BR-1: lock + mark the quote USED for the buyer. Never retried (not idempotent)."""
        token = await self.service_token()
        try:
            resp = await self.http.post(
                f"{self.quote_url}/internal/quotes/{quote_id}/consume",
                json={"customerId": buyer},
                headers=self._headers(token),
            )
        except httpx.HTTPError as e:
            raise errors.dependency_unavailable("quote-service") from e
        if resp.status_code != 200:
            raise _quote_error(resp.status_code)
        return QuoteData.of(resp.json())

    async def get_quote(self, quote_id: str, caller_token: str) -> QuoteData:
        """Read a quote with the caller's token (renewal plan check, LIFE nominee pre-check)."""
        try:
            resp = await self.http.get(
                f"{self.quote_url}/quotes/{quote_id}", headers=self._headers(caller_token)
            )
        except httpx.HTTPError as e:
            raise errors.dependency_unavailable("quote-service") from e
        if resp.status_code != 200:
            raise _quote_error(resp.status_code)
        return QuoteData.of(resp.json())

    async def eligibility(self, customer_id: str, quote: QuoteData) -> dict[str, Any]:
        """ADR-0008: may this customer hold `quote.sum_insured` of this product? Fails closed (503)."""
        if not self.kyc_url:
            return {"eligible": True, "reasons": []}
        token = await self.service_token()
        params: dict[str, Any] = {
            "productType": quote.product_type,
            "sumInsured": quote.sum_insured,
            "quoteId": quote.id,
        }
        if quote.age is not None:
            params["age"] = quote.age
        try:
            resp = await self.http.get(
                f"{self.kyc_url}/internal/kyc/{customer_id}/eligibility",
                params=params,
                headers=self._headers(token),
            )
        except httpx.HTTPError as e:
            raise errors.dependency_unavailable("kyc-service") from e
        if resp.status_code != 200:
            log.error("kyc_eligibility_failed", status=resp.status_code)
            raise errors.dependency_unavailable("kyc-service")
        body: dict[str, Any] = resp.json()
        return body

    async def is_assigned(self, customer_id: str, agent_token: str) -> bool:
        """BR-2: auth-service answers 200 to an AGENT only for an assigned customer."""
        try:
            resp = await self.http.get(
                f"{self.auth_url}/auth/users/{customer_id}", headers=self._headers(agent_token)
            )
        except httpx.HTTPError as e:
            raise errors.dependency_unavailable("auth-service") from e
        if resp.status_code == 200:
            return True
        if resp.status_code in (403, 404):
            return False
        raise errors.dependency_unavailable("auth-service")
