"""Agent tools: JSON schemas for the model + executors.

Every read-only tool calls a platform service with the CALLER's own bearer token, so the owning service
still enforces RBAC and ownership (ADR-0005 §5). `propose_support_task` is the only write and it is local:
it records an AgentTask for a human; the agent never cancels, refunds or changes anything itself.
"""

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import structlog

from app.core.config import Settings
from app.core.security import Principal
from app.models.tables import TASK_TYPES

log = structlog.get_logger()

RESULT_CAP_CHARS = 4000
_SAFE_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_PRODUCT_TYPES = ("HEALTH", "MOTOR", "LIFE")

TaskCreator = Callable[[str, str, str | None], Awaitable[dict[str, Any]]]


def _fn(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


_ID = {"type": "string", "description": "UUID"}
_PRODUCT = {"type": "string", "enum": list(_PRODUCT_TYPES)}

TOOL_SPECS: list[dict[str, Any]] = [
    _fn(
        "search_knowledge",
        "Search Nexora policy wordings, T&Cs, claim guides and FAQs. Use for coverage, exclusions, waiting "
        "periods, claim procedures and any 'how does X work' question. Cite the document titles returned.",
        {"query": {"type": "string"}, "productType": _PRODUCT},
        ["query"],
    ),
    _fn(
        "list_plans",
        "List insurance products on sale with starting premiums (paise).",
        {"productType": _PRODUCT},
        [],
    ),
    _fn("list_my_policies", "List the user's policies (or, for staff, the policies they may see).", {}, []),
    _fn("get_policy", "Get one policy by its id (UUID).", {"policyId": _ID}, ["policyId"]),
    _fn("list_my_claims", "List the user's claims with status and amounts (paise).", {}, []),
    _fn("get_claim", "Get one claim by its id (UUID).", {"claimId": _ID}, ["claimId"]),
    _fn("list_my_payments", "List the user's premium payments and refunds.", {}, []),
    _fn(
        "propose_support_task",
        "Escalate to a human. REQUIRED for anything that changes data or money: cancelling a policy, "
        "refunds, disputing a claim decision, changing personal details, or when the user asks for a "
        "person. The user is asked to confirm first; once confirmed an agent/admin reviews the task.",
        {
            "type": {"type": "string", "enum": list(TASK_TYPES)},
            "summary": {"type": "string", "description": "What the user wants, in one or two sentences"},
            "customerId": {"type": "string", "description": "Staff only: the customer this task is for"},
        },
        ["type", "summary"],
    ),
]
TOOLS_BY_NAME: dict[str, dict[str, Any]] = {t["function"]["name"]: t for t in TOOL_SPECS}

# ADR-0013 §3: each specialist sees and may call only these tools (BR-13).
SPECIALIST_TOOLS: dict[str, tuple[str, ...]] = {
    "KNOWLEDGE": ("search_knowledge",),
    "PLAN_ADVISOR": ("list_plans", "search_knowledge"),
    "POLICY_SERVICING": ("list_my_policies", "get_policy", "list_my_payments", "propose_support_task"),
    "CLAIMS_HELP": ("list_my_claims", "get_claim", "search_knowledge", "propose_support_task"),
}


@dataclass
class ToolOutcome:
    result: dict[str, Any]
    citations: list[dict[str, str]] = field(default_factory=list)
    task: dict[str, Any] | None = None


def _flat(obj: dict[str, Any]) -> dict[str, Any]:
    """Keep scalars and short scalar lists; drop nested objects (e.g. nominee PII, document metadata)."""
    out: dict[str, Any] = {}
    for key, value in obj.items():
        if isinstance(value, str):
            out[key] = value[:300]
        elif value is None or isinstance(value, bool | int | float):
            out[key] = value
        elif isinstance(value, list) and all(isinstance(v, str | int | float | bool) for v in value):
            out[key] = value[:5]
    return out


def _items_payload(body: Any) -> dict[str, Any]:
    items = body.get("items", []) if isinstance(body, dict) else body if isinstance(body, list) else []
    payload: dict[str, Any] = {"items": [_flat(i) for i in items[:10] if isinstance(i, dict)]}
    if isinstance(body, dict) and isinstance(body.get("total"), int):
        payload["total"] = body["total"]
    while len(json.dumps(payload)) > RESULT_CAP_CHARS and payload["items"]:
        payload["items"].pop()
        payload["truncated"] = True
    return payload


def _object_payload(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        return {"error": "UNEXPECTED_RESPONSE"}
    out = _flat(body)
    return out if len(json.dumps(out)) <= RESULT_CAP_CHARS else {k: out[k] for k in list(out)[:15]}


class ToolRunner:
    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        self.http = http
        self.s = settings

    async def run(
        self, name: str, args: dict[str, Any], principal: Principal, create_task: TaskCreator
    ) -> ToolOutcome:
        handler = getattr(self, f"_t_{name}", None)
        if handler is None:
            return ToolOutcome({"error": "UNKNOWN_TOOL"})
        try:
            outcome: ToolOutcome = await handler(args, principal, create_task)
            return outcome
        except (TypeError, ValueError, KeyError):
            return ToolOutcome({"error": "INVALID_ARGUMENTS"})

    # ---------------------------------------------------------------- http helper

    async def _call(self, method: str, url: str, principal: Principal, **kwargs: Any) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {principal.token}"}
        try:
            resp = await self.http.request(
                method, url, headers=headers, timeout=self.s.http_timeout_seconds, **kwargs
            )
        except httpx.HTTPError as e:
            log.warning("tool.upstream_error", error=type(e).__name__)
            return 503, None
        if resp.status_code >= 500:
            return 503, None
        try:
            body = resp.json() if resp.content else None
        except ValueError:
            body = None
        return resp.status_code, body

    @staticmethod
    def _error(status: int) -> ToolOutcome | None:
        if status == 503:
            return ToolOutcome({"error": "UNAVAILABLE"})
        if status in (401, 403):
            return ToolOutcome({"error": "FORBIDDEN"})
        if status == 404:
            return ToolOutcome({"error": "NOT_FOUND"})
        if status >= 400:
            return ToolOutcome({"error": "REQUEST_REJECTED"})
        return None

    async def _list(self, url: str, principal: Principal, params: dict[str, Any]) -> ToolOutcome:
        status, body = await self._call("GET", url, principal, params=params)
        return self._error(status) or ToolOutcome(_items_payload(body))

    async def _get(self, base: str, raw_id: Any, principal: Principal) -> ToolOutcome:
        ident = str(raw_id or "")
        if not _SAFE_ID.match(ident):  # never let model output shape the upstream path
            return ToolOutcome({"error": "INVALID_ARGUMENTS"})
        status, body = await self._call("GET", f"{base}/{ident}", principal)
        return self._error(status) or ToolOutcome(_object_payload(body))

    def _record_base(self, kind: str) -> str:
        return {
            "policy": f"{self.s.policy_service_url}/policies",
            "claim": f"{self.s.claims_service_url}/claims",
            "payment": f"{self.s.payment_service_url}/payments",
        }[kind]

    async def records(self, kind: str, p: Principal, customer_id: str | None = None) -> ToolOutcome:
        """The caller's policies / claims / payments, optionally narrowed to one customer (staff focus)."""
        params: dict[str, Any] = {"size": 20}
        if customer_id and kind == "policy":
            params["customerId"] = customer_id
        outcome = await self._list(self._record_base(kind), p, params)
        if customer_id and "items" in outcome.result:  # claims/payments take no customerId filter upstream
            outcome.result["items"] = [
                i for i in outcome.result["items"] if str(i.get("customerId")) == customer_id
            ]
            outcome.result.pop("total", None)
        return outcome

    async def record(self, kind: str, raw_id: str, p: Principal) -> ToolOutcome:
        return await self._get(self._record_base(kind), raw_id, p)

    async def customer_directory(self, p: Principal) -> list[dict[str, str]]:
        """Customers a staff caller may see (ADR-0014): AGENT → assigned, ADMIN → all. Others → none."""
        if p.role == "AGENT":
            url, params = f"{self.s.auth_service_url}/auth/agents/me/customers", {"size": "100"}
        elif p.role == "ADMIN":
            url, params = f"{self.s.auth_service_url}/auth/users", {"role": "CUSTOMER", "size": "100"}
        else:
            return []
        status, body = await self._call("GET", url, p, params=params)
        items = body.get("items", []) if status == 200 and isinstance(body, dict) else []
        return [
            {"id": str(i["id"]), "name": str(i["fullName"])[:80]}
            for i in items
            if isinstance(i, dict) and i.get("id") and i.get("fullName")
        ]

    # ---------------------------------------------------------------- tools

    async def _t_search_knowledge(self, args: dict[str, Any], p: Principal, _c: TaskCreator) -> ToolOutcome:
        query = str(args["query"]).strip()[:1000]
        if len(query) < 2:
            return ToolOutcome({"error": "INVALID_ARGUMENTS"})
        body: dict[str, Any] = {"query": query, "topK": 4}
        if args.get("productType") in _PRODUCT_TYPES:
            body["productType"] = args["productType"]
        status, data = await self._call("POST", f"{self.s.rag_service_url}/knowledge/search", p, json=body)
        if err := self._error(status):
            return err
        results = []
        citations = []
        for r in (data or {}).get("results", [])[:4]:
            if not isinstance(r, dict):
                continue
            content = str(r.get("content", ""))
            results.append(
                {
                    "documentId": r.get("documentId"),
                    "title": r.get("title"),
                    "docType": r.get("docType"),
                    "content": content[:800],
                    "score": r.get("score"),
                }
            )
            if r.get("documentId") and r.get("title"):
                citations.append(
                    {"documentId": str(r["documentId"]), "title": str(r["title"]), "excerpt": content[:300]}
                )
        return ToolOutcome({"results": results}, citations=citations)

    async def _t_list_plans(self, args: dict[str, Any], p: Principal, _c: TaskCreator) -> ToolOutcome:
        params: dict[str, Any] = {"size": 20}
        if args.get("productType") in _PRODUCT_TYPES:
            params["type"] = args["productType"]
        return await self._list(f"{self.s.catalog_service_url}/catalog/products", p, params)

    async def _t_list_my_policies(self, _a: dict[str, Any], p: Principal, _c: TaskCreator) -> ToolOutcome:
        return await self._list(f"{self.s.policy_service_url}/policies", p, {"size": 20})

    async def _t_get_policy(self, args: dict[str, Any], p: Principal, _c: TaskCreator) -> ToolOutcome:
        return await self._get(f"{self.s.policy_service_url}/policies", args.get("policyId"), p)

    async def _t_list_my_claims(self, _a: dict[str, Any], p: Principal, _c: TaskCreator) -> ToolOutcome:
        return await self._list(f"{self.s.claims_service_url}/claims", p, {"size": 20})

    async def _t_get_claim(self, args: dict[str, Any], p: Principal, _c: TaskCreator) -> ToolOutcome:
        return await self._get(f"{self.s.claims_service_url}/claims", args.get("claimId"), p)

    async def _t_list_my_payments(self, _a: dict[str, Any], p: Principal, _c: TaskCreator) -> ToolOutcome:
        return await self._list(f"{self.s.payment_service_url}/payments", p, {"size": 20})

    async def _t_propose_support_task(
        self, args: dict[str, Any], p: Principal, create_task: TaskCreator
    ) -> ToolOutcome:
        task_type = args.get("type") if args.get("type") in TASK_TYPES else "OTHER"
        summary = str(args.get("summary") or "").strip()[:500] or "Customer asked for help from a person."
        customer = args.get("customerId") if p.role != "CUSTOMER" else None
        task = await create_task(str(task_type), summary, str(customer) if customer else None)
        return ToolOutcome({"task": {k: task[k] for k in ("id", "type", "status")}}, task=task)
