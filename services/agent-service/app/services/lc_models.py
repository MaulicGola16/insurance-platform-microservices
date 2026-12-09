"""LangChain chat models for the agent graph (ADR-0013).

- Azure OpenAI: `ChatOpenAI` on the v1 endpoint (ADR-0005 §2 settings, `api-key` header).
- Offline / tests: `ProtocolChatModel` adapts any `llm.ChatModel` (the deterministic `LocalChatModel`, or a
  scripted test model) to LangChain's `BaseChatModel`, so the same graph runs with or without Azure.

Model errors become `DEPENDENCY_UNAVAILABLE` (503); an Azure content-filter refusal becomes a polite reply.
Never log prompts, replies or the API key.
"""

import json
from collections.abc import Sequence
from typing import Any

import httpx
import openai
import structlog
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_openai import ChatOpenAI
from pydantic import ConfigDict, SecretStr

from app.core import errors
from app.core.config import Settings
from app.services.llm import ChatModel, normalise_endpoint

log = structlog.get_logger()

CONTENT_FILTER_REPLY = "I'm sorry, I can't help with that request."


def to_dicts(messages: Sequence[BaseMessage]) -> list[dict[str, Any]]:
    """LangChain messages → OpenAI-style dicts (what `llm.ChatModel.complete` expects)."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if isinstance(m, SystemMessage):
            out.append({"role": "system", "content": m.content})
        elif isinstance(m, HumanMessage):
            out.append({"role": "user", "content": m.content})
        elif isinstance(m, ToolMessage):
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
        elif isinstance(m, AIMessage):
            msg: dict[str, Any] = {"role": "assistant", "content": m.content or None}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {"name": c["name"], "arguments": json.dumps(c["args"])},
                    }
                    for c in m.tool_calls
                ]
            out.append(msg)
    return out


class ProtocolChatModel(BaseChatModel):
    """A `BaseChatModel` over an `llm.ChatModel` (async only)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    inner: Any

    @property
    def _llm_type(self) -> str:
        return "nexora-protocol"

    @property
    def label(self) -> str:
        return str(getattr(self.inner, "name", "unknown"))

    def _generate(self, *_args: Any, **_kwargs: Any) -> ChatResult:
        raise NotImplementedError("async only")

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        reply = await self.inner.complete(to_dicts(messages), list(kwargs.get("tools") or []))
        message = AIMessage(
            content=reply.content or "",
            tool_calls=[
                {"name": c.name, "args": c.arguments, "id": c.id, "type": "tool_call"}
                for c in reply.tool_calls
            ],
        )
        return ChatResult(generations=[ChatGeneration(message=message)])

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> Runnable[Any, AIMessage]:
        return self.bind(tools=[convert_to_openai_tool(t) for t in tools], **kwargs)


def build_chat_model(
    settings: Settings, fallback: ChatModel, http_async_client: httpx.AsyncClient | None = None
) -> BaseChatModel:
    if not settings.llm_enabled:
        return ProtocolChatModel(inner=fallback)
    key = settings.azure_openai_api_key
    return ChatOpenAI(
        http_async_client=http_async_client,
        model=settings.azure_openai_chat_deployment,
        base_url=normalise_endpoint(settings.azure_openai_endpoint),
        api_key=SecretStr(key),
        default_headers={"api-key": key},
        timeout=settings.llm_timeout_seconds,
        max_retries=2,
        max_completion_tokens=settings.llm_max_completion_tokens,
        use_responses_api=False,
    )


def model_label(model: BaseChatModel) -> str:
    if isinstance(model, ProtocolChatModel):
        return model.label
    return str(getattr(model, "model_name", None) or type(model).__name__)


def _content_filtered(e: openai.BadRequestError) -> bool:
    body = e.body if isinstance(e.body, dict) else {}
    err = body.get("error", body)
    return e.code == "content_filter" or (isinstance(err, dict) and err.get("code") == "content_filter")


async def call_model(
    model: BaseChatModel, messages: list[BaseMessage], tools: list[dict[str, Any]]
) -> AIMessage:
    """One model round. Tools are offered only when given (the last round offers none)."""
    runnable: Runnable[Any, Any] = model.bind_tools(tools) if tools else model
    try:
        result = await runnable.ainvoke(messages)
    except openai.BadRequestError as e:
        if _content_filtered(e):
            log.warning("llm.content_filtered")
            return AIMessage(content=CONTENT_FILTER_REPLY)
        log.warning("llm.error", status=e.status_code)
        raise errors.dependency_unavailable("Language model") from e
    except openai.APIError as e:
        log.warning("llm.error", error=type(e).__name__)
        raise errors.dependency_unavailable("Language model") from e
    if not isinstance(result, AIMessage):  # pragma: no cover - chat models always return AIMessage
        raise errors.dependency_unavailable("Language model")
    return result
