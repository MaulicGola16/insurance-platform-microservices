"""LangChain model layer (ADR-0013): Azure request shape, error mapping, protocol adapter."""

import json
from typing import Any

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI

from app.core.config import Settings
from app.core.errors import AppError
from app.services.lc_models import (
    CONTENT_FILTER_REPLY,
    ProtocolChatModel,
    build_chat_model,
    call_model,
    model_label,
    to_dicts,
)
from app.services.llm import LocalChatModel, ModelReply, ToolCall
from app.services.tools import TOOLS_BY_NAME

AZURE = {
    "database_url": "postgresql+asyncpg://x/y",
    "azure_openai_endpoint": "https://demo.openai.azure.com/openai/",
    "azure_openai_api_key": "test-key-not-real",
    "azure_openai_chat_deployment": "gpt-4.1-mini",
    "llm_max_completion_tokens": 321,
}


def _completion(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "gpt-4.1-mini",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", **message}}],
    }


def _azure(handler: Any) -> ChatOpenAI:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    model = build_chat_model(Settings(**AZURE), LocalChatModel(), http_async_client=client)
    assert isinstance(model, ChatOpenAI)
    return model


async def test_azure_request_shape_and_tool_calls() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        call = {"id": "call_1", "type": "function", "function": {"name": "list_my_claims", "arguments": "{}"}}
        return httpx.Response(200, json=_completion({"content": None, "tool_calls": [call]}))

    model = _azure(handler)
    answer = await call_model(model, [HumanMessage("my claims")], [TOOLS_BY_NAME["list_my_claims"]])
    assert answer.tool_calls[0]["name"] == "list_my_claims"
    req = seen[0]
    assert str(req.url) == "https://demo.openai.azure.com/openai/v1/chat/completions"
    assert req.headers["api-key"] == "test-key-not-real"
    body = json.loads(req.content)
    assert body["model"] == "gpt-4.1-mini" and body["max_completion_tokens"] == 321
    assert "temperature" not in body  # reasoning deployments reject it
    assert body["tools"][0]["function"]["name"] == "list_my_claims"
    assert model_label(model) == "gpt-4.1-mini"


async def test_azure_content_filter_becomes_refusal() -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": "content_filter", "message": "filtered"}})

    answer = await call_model(_azure(handler), [HumanMessage("x")], [])
    assert answer.content == CONTENT_FILTER_REPLY


@pytest.mark.parametrize("status", [400, 401, 500])
async def test_azure_errors_become_503(status: int) -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"code": "other", "message": "no"}})

    model = _azure(handler).model_copy(update={"max_retries": 0})
    with pytest.raises(AppError) as e:
        await call_model(model, [HumanMessage("x")], [])
    assert e.value.status == 503 and e.value.code == "DEPENDENCY_UNAVAILABLE"


async def test_transport_error_becomes_503() -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    model = _azure(handler).model_copy(update={"max_retries": 0})
    with pytest.raises(AppError):
        await call_model(model, [HumanMessage("x")], [])


def test_offline_settings_give_protocol_model() -> None:
    model = build_chat_model(Settings(database_url="postgresql+asyncpg://x/y"), LocalChatModel())
    assert isinstance(model, ProtocolChatModel) and model_label(model) == "local-fallback"
    with pytest.raises(NotImplementedError):
        model.invoke("sync calls are not supported")


def test_to_dicts_round_trip() -> None:
    msgs = [
        SystemMessage("sys"),
        HumanMessage("hi"),
        AIMessage(
            "", tool_calls=[{"name": "get_claim", "args": {"claimId": "c1"}, "id": "t1", "type": "tool_call"}]
        ),
        ToolMessage('{"ok": 1}', tool_call_id="t1"),
        AIMessage("done"),
    ]
    assert to_dicts(msgs) == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "t1",
                    "type": "function",
                    "function": {"name": "get_claim", "arguments": '{"claimId": "c1"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "t1", "content": '{"ok": 1}'},
        {"role": "assistant", "content": "done"},
    ]


async def test_protocol_model_passes_tools_and_returns_tool_calls() -> None:
    class Spy:
        name = "spy"

        def __init__(self) -> None:
            self.tools: list[Any] = []

        async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
            self.tools = tools
            return ModelReply(None, [ToolCall("c1", "search_knowledge", {"query": "waiting period"})])

    spy = Spy()
    answer = await call_model(
        ProtocolChatModel(inner=spy), [HumanMessage("q")], [TOOLS_BY_NAME["search_knowledge"]]
    )
    assert [t["function"]["name"] for t in spy.tools] == ["search_knowledge"]
    assert answer.tool_calls == [
        {"name": "search_knowledge", "args": {"query": "waiting period"}, "id": "c1", "type": "tool_call"}
    ]


def test_bad_request_without_body_is_not_content_filter() -> None:
    from app.services.lc_models import _content_filtered

    resp = httpx.Response(400, request=httpx.Request("POST", "https://x"))
    assert _content_filtered(openai.BadRequestError("bad", response=resp, body=None)) is False
