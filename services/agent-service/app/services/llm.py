"""Chat models behind one interface (ADR-0005 §2-3).

- `AzureOpenAIChat`: Azure OpenAI / Foundry via the OpenAI-compatible v1 API, plain httpx, `api-key` header.
- `LocalChatModel`: deterministic offline fallback that emulates tool calling with keyword routing.

Never log the API key, prompts or user text — only status codes and error types.
"""

import asyncio
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import structlog

from app.core import errors

log = structlog.get_logger()

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_RETRIES = 2


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ModelReply:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)

    def as_message(self) -> dict[str, Any]:
        """The assistant message to append to the transcript before the tool results."""
        msg: dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                }
                for c in self.tool_calls
            ]
        return msg


class ChatModel(Protocol):
    name: str

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply: ...


def normalise_endpoint(endpoint: str) -> str:
    """`https://x.openai.azure.com/`, `…/openai` or `…/openai/v1/` → `https://x.openai.azure.com/openai/v1`."""
    base = endpoint.strip().rstrip("/")
    for suffix in ("/openai/v1", "/openai"):
        if base.lower().endswith(suffix):
            base = base[: -len(suffix)]
            break
    return f"{base.rstrip('/')}/openai/v1"


def _parse_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


class AzureOpenAIChat:
    def __init__(
        self,
        http: httpx.AsyncClient,
        endpoint: str,
        api_key: str,
        deployment: str,
        timeout: float = 30.0,
        max_completion_tokens: int = 800,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.http = http
        self.url = f"{normalise_endpoint(endpoint)}/chat/completions"
        self._api_key = api_key
        self.name = deployment
        self.timeout = timeout
        self.max_completion_tokens = max_completion_tokens
        self._sleep = sleep

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        body: dict[str, Any] = {
            "model": self.name,
            "messages": messages,
            "max_completion_tokens": self.max_completion_tokens,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        resp = await self._post(body)
        if resp.status_code == 400 and self._content_filtered(resp):
            log.warning("llm.content_filtered")
            return ModelReply("I'm sorry, I can't help with that request.")
        if resp.status_code >= 400:
            log.warning("llm.error", status=resp.status_code)
            raise errors.dependency_unavailable("Language model")
        try:
            message = resp.json()["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError) as e:
            log.warning("llm.bad_response", error=type(e).__name__)
            raise errors.dependency_unavailable("Language model") from e
        calls = [
            ToolCall(
                id=str(c.get("id") or uuid.uuid4()),
                name=str(c.get("function", {}).get("name", "")),
                arguments=_parse_arguments(c.get("function", {}).get("arguments")),
            )
            for c in message.get("tool_calls") or []
            if c.get("type", "function") == "function"
        ]
        return ModelReply(content=message.get("content"), tool_calls=calls)

    async def _post(self, body: dict[str, Any]) -> httpx.Response:
        headers = {"api-key": self._api_key, "content-type": "application/json"}
        for attempt in range(MAX_RETRIES + 1):
            last = attempt == MAX_RETRIES
            try:
                resp = await self.http.post(self.url, json=body, headers=headers, timeout=self.timeout)
            except httpx.HTTPError as e:
                log.warning("llm.transport_error", error=type(e).__name__, attempt=attempt)
                if last:
                    raise errors.dependency_unavailable("Language model") from e
                await self._sleep(0.5 * 2**attempt)
                continue
            if resp.status_code in RETRY_STATUSES and not last:
                log.warning("llm.retry", status=resp.status_code, attempt=attempt)
                await self._sleep(self._retry_after(resp, attempt))
                continue
            return resp
        raise errors.dependency_unavailable("Language model")  # pragma: no cover - loop always returns/raises

    @staticmethod
    def _retry_after(resp: httpx.Response, attempt: int) -> float:
        try:
            return min(float(resp.headers.get("retry-after", "")), 5.0)
        except ValueError:
            return 0.5 * 2**attempt

    @staticmethod
    def _content_filtered(resp: httpx.Response) -> bool:
        try:
            err = resp.json().get("error", {})
        except ValueError:
            return False
        return isinstance(err, dict) and err.get("code") == "content_filter"


# --------------------------------------------------------------------------------------------- local fallback

_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_PRODUCT = re.compile(r"\b(health|motor|car|bike|vehicle|life|term)\b", re.IGNORECASE)
_PRODUCT_MAP = {"health": "HEALTH", "life": "LIFE", "term": "LIFE"}


def _has(text: str, *words: str) -> bool:
    return any(re.search(rf"\b{w}", text) for w in words)


def _task_type(text: str) -> str:
    if _has(text, "cancel"):
        return "CANCEL_POLICY"
    if _has(text, "refund"):
        return "REFUND_REQUEST"
    if _has(text, "dispute", "appeal"):
        return "CLAIM_DISPUTE"
    if _has(text, "change", "update") and _has(
        text, "address", "phone", "email", "nominee", "name", "detail"
    ):
        return "UPDATE_DETAILS"
    if _has(text, "human", "agent", "call me", "callback", "someone", "person"):
        return "HUMAN_CALLBACK"
    return "OTHER"


def _rupees(paise: Any) -> str:
    if not isinstance(paise, int) or isinstance(paise, bool):
        return ""
    return f"₹{paise / 100:,.2f}".replace(".00", "")


def _amount(item: dict[str, Any]) -> str:
    for key in ("approvedAmount", "claimedAmount", "premiumAmount", "amount", "startingPremium"):
        if isinstance(item.get(key), int):
            return _rupees(item[key])
    return ""


class LocalChatModel:
    """Keyword-routed stand-in for a tool-calling model: deterministic and offline (demos/tests)."""

    name = "local-fallback"

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        last_user = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=-1)
        tail = messages[last_user + 1 :]
        if any(m["role"] == "tool" for m in tail):
            return ModelReply(self._summarise(tail))
        question = str(messages[last_user]["content"]) if last_user >= 0 else ""
        available = {t["function"]["name"] for t in tools}
        calls = [c for c in self.route(question) if c.name in available]
        if not calls:
            return ModelReply("I can help with plans, policies, claims, payments and policy terms.")
        return ModelReply(None, calls)

    @staticmethod
    def route(question: str) -> list[ToolCall]:
        text = question.lower()

        def call(name: str, **args: Any) -> ToolCall:
            return ToolCall(id=f"call_{uuid.uuid4().hex[:12]}", name=name, arguments=args)

        ids = _UUID.findall(question)
        if _has(
            text, "cancel", "refund", "dispute", "appeal", "human", "talk to", "speak to", "callback"
        ) or (
            _has(text, "change", "update") and _has(text, "address", "phone", "email", "nominee", "detail")
        ):
            return [call("propose_support_task", type=_task_type(text), summary=question[:500])]
        if _has(text, "claim"):
            return [call("get_claim", claimId=ids[0])] if ids else [call("list_my_claims")]
        if _has(text, "payment", "paid", "pay ", "premium due", "transaction"):
            return [call("list_my_payments")]
        if _has(text, "my polic", "polic", "renew"):
            if ids:
                return [call("get_policy", policyId=ids[0])]
            if not _has(text, "cover", "exclu", "waiting", "term", "condition", "what does"):
                return [call("list_my_policies")]
        if _has(text, "plan", "price", "cost", "compare", "quote", "buy", "premium"):
            m = _PRODUCT.search(text)
            args: dict[str, Any] = {}
            if m:
                args["productType"] = _PRODUCT_MAP.get(m.group(1).lower(), "MOTOR")
            return [call("list_plans", **args), call("search_knowledge", query=question[:500])]
        return [call("search_knowledge", query=question[:500])]

    def _summarise(self, tail: list[dict[str, Any]]) -> str:
        names: dict[str, str] = {}
        for m in tail:
            for c in m.get("tool_calls") or []:
                names[c["id"]] = c["function"]["name"]
        parts = []
        for m in tail:
            if m["role"] != "tool":
                continue
            try:
                result = json.loads(m["content"])
            except (TypeError, ValueError):
                result = {}
            parts.append(self._describe(names.get(m.get("tool_call_id", ""), ""), result))
        return "\n\n".join(p for p in parts if p) or "I couldn't find anything relevant."

    @staticmethod
    def _describe(tool: str, result: dict[str, Any]) -> str:
        err = result.get("error")
        if err == "UNAVAILABLE":
            return "That information is temporarily unavailable — please try again shortly."
        if err == "NOT_ALLOWED":
            return "I can't look that up here."
        if err:
            return "I couldn't find that record for your account."
        if tool == "propose_support_task":
            if result.get("discarded"):
                return "No problem — I haven't raised a request. Is there anything else I can help with?"
            task = result.get("task", {})
            return (
                f"I've raised a request ({task.get('type', 'OTHER')}) for our team. A human will review it "
                f"and get back to you. Reference: {task.get('id', '')}."
            )
        if tool == "search_knowledge":
            hits = result.get("results") or []
            if not hits:
                return (
                    "I couldn't find this in our policy documents. A human agent can help if you need more."
                )
            top = hits[0]
            excerpt = str(top.get("content", ""))[:400].strip()
            return f"According to “{top.get('title', 'our documents')}”: {excerpt}"
        items = result.get("items")
        if items is None:
            items = [result] if result else []
        if not items:
            return {
                "list_my_claims": "You have no claims on record.",
                "list_my_policies": "You have no policies yet.",
                "list_my_payments": "You have no payments yet.",
                "list_plans": "No plans are available right now.",
            }.get(tool, "Nothing found.")
        label = {
            "list_my_claims": "Your claims",
            "get_claim": "Claim details",
            "list_my_policies": "Your policies",
            "get_policy": "Policy details",
            "list_my_payments": "Your payments",
            "list_plans": "Available products",
        }.get(tool, "Results")
        lines = []
        for it in items[:5]:
            ref = it.get("claimNumber") or it.get("policyNumber") or it.get("name") or it.get("id", "")
            bits = [str(ref)]
            if it.get("planName"):
                bits.append(str(it["planName"]))
            if it.get("status"):
                bits.append(str(it["status"]))
            if amt := _amount(it):
                bits.append(("from " if "startingPremium" in it else "") + amt)
            lines.append("• " + " — ".join(b for b in bits if b))
        return f"{label}:\n" + "\n".join(lines)
