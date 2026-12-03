"""Sync calls to other services: policy-service and kyc-service (SERVICE token), rag-service (caller's token)."""

import asyncio
import time
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
import structlog

log = structlog.get_logger()


class DependencyError(Exception):
    """An upstream service could not answer. Message never contains secrets."""


@dataclass(frozen=True)
class PolicyInfo:
    id: str
    policy_number: str | None
    customer_id: str
    product_type: str
    plan_name: str
    sum_insured: int
    start_date: date | None
    end_date: date | None
    status: str

    @staticmethod
    def of(body: dict[str, Any]) -> "PolicyInfo":
        def day(value: Any) -> date | None:
            return date.fromisoformat(value) if value else None

        return PolicyInfo(
            id=str(body["id"]),
            policy_number=body.get("policyNumber"),
            customer_id=str(body["customerId"]),
            product_type=str(body["productType"]),
            plan_name=str(body.get("planName") or ""),
            sum_insured=int(body["sumInsured"]),
            start_date=day(body.get("startDate")),
            end_date=day(body.get("endDate")),
            status=str(body["status"]),
        )


class PolicyClient:
    """GET /internal/policies/{id} with a cached client-credentials SERVICE token."""

    def __init__(self, http: httpx.AsyncClient, auth_url: str, policy_url: str, client_id: str, secret: str) -> None:
        self.http = http
        self.auth_url = auth_url.rstrip("/")
        self.policy_url = policy_url.rstrip("/")
        self.client_id = client_id
        self.secret = secret
        self._token = ""
        self._expiry = 0.0
        self._lock = asyncio.Lock()

    async def _service_token(self) -> str:
        async with self._lock:
            if self._token and time.monotonic() < self._expiry - 30:
                return self._token
            if not self.secret:
                raise DependencyError("SERVICE_CLIENT_SECRET is not configured")
            try:
                resp = await self.http.post(
                    f"{self.auth_url}/internal/token", json={"clientId": self.client_id, "clientSecret": self.secret}
                )
            except httpx.HTTPError as e:
                raise DependencyError("auth-service unavailable") from e
            if resp.status_code != 200:
                log.warning("service_token_failed", status=resp.status_code)
                raise DependencyError("auth-service refused the service token")
            body = resp.json()
            self._token = str(body["accessToken"])
            self._expiry = time.monotonic() + float(body.get("expiresIn", 300))
            return self._token

    async def get(self, policy_id: str) -> PolicyInfo | None:
        token = await self._service_token()
        for attempt in range(3):
            try:
                resp = await self.http.get(
                    f"{self.policy_url}/internal/policies/{policy_id}", headers={"Authorization": f"Bearer {token}"}
                )
            except httpx.HTTPError as e:
                if attempt == 2:
                    raise DependencyError("policy-service unavailable") from e
                await asyncio.sleep(0.2 * (attempt + 1))
                continue
            if resp.status_code == 404:
                return None
            if resp.status_code != 200:
                log.warning("policy_lookup_failed", status=resp.status_code)
                raise DependencyError("policy-service error")
            return PolicyInfo.of(resp.json())
        raise DependencyError("policy-service unavailable")  # pragma: no cover


class KycClient:
    """kyc-service GET /internal/kyc/{customerId} (ADR-0008). Shares the SERVICE token cache of PolicyClient."""

    def __init__(self, http: httpx.AsyncClient, kyc_url: str, tokens: PolicyClient) -> None:
        self.http = http
        self.kyc_url = kyc_url.rstrip("/")
        self.tokens = tokens

    @property
    def enabled(self) -> bool:
        return bool(self.kyc_url)

    async def status(self, customer_id: str) -> dict[str, Any]:
        token = await self.tokens._service_token()
        try:
            resp = await self.http.get(
                f"{self.kyc_url}/internal/kyc/{customer_id}", headers={"Authorization": f"Bearer {token}"}
            )
        except httpx.HTTPError as e:
            raise DependencyError("kyc-service unavailable") from e
        if resp.status_code != 200:
            log.warning("kyc_lookup_failed", status=resp.status_code)
            raise DependencyError("kyc-service error")
        body: dict[str, Any] = resp.json()
        return body


class KnowledgeClient:
    """rag-service /knowledge/search with the caller's own JWT (SERVICE tokens are rejected there)."""

    def __init__(self, http: httpx.AsyncClient, rag_url: str) -> None:
        self.http = http
        self.rag_url = rag_url.rstrip("/")

    async def search(self, token: str, query: str, product_type: str | None, top_k: int = 4) -> list[dict[str, Any]]:
        if not self.rag_url or not token:
            return []
        body: dict[str, Any] = {"query": query[:1000], "topK": top_k}
        if product_type:
            body["productType"] = product_type
        try:
            resp = await self.http.post(
                f"{self.rag_url}/knowledge/search", json=body, headers={"Authorization": f"Bearer {token}"}
            )
        except httpx.HTTPError:
            log.warning("knowledge_search_unavailable")
            return []
        if resp.status_code != 200:
            log.warning("knowledge_search_failed", status=resp.status_code)
            return []
        return list(resp.json().get("results") or [])
