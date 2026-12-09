import json
from typing import Any

import httpx
import pytest

from app.core.errors import AppError
from app.services.llm import AzureOpenAIChat, LocalChatModel, ModelReply, ToolCall, normalise_endpoint
from app.services.tools import TOOL_SPECS


@pytest.mark.parametrize(
    "raw",
    [
        "https://foundry-x.openai.azure.com",
        "https://foundry-x.openai.azure.com/",
        "https://foundry-x.openai.azure.com/openai",
        "https://foundry-x.openai.azure.com/openai/v1/",
        " https://foundry-x.openai.azure.com/OpenAI/v1 ",
    ],
)
def test_normalise_endpoint(raw: str) -> None:
    assert normalise_endpoint(raw) == "https://foundry-x.openai.azure.com/openai/v1"


def _completion(message: dict[str, Any]) -> dict[str, Any]:
    return {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}


class Recorder:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = responses
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


async def _no_sleep(_s: float) -> None:
    return None


def _client(rec: Recorder) -> AzureOpenAIChat:
    http = httpx.AsyncClient(transport=httpx.MockTransport(rec))
    return AzureOpenAIChat(http, "https://res.openai.azure.com/", "k-123", "gpt-4.1-mini", sleep=_no_sleep)


async def test_tool_call_round_trip() -> None:
    rec = Recorder(
        [
            httpx.Response(
                200,
                json=_completion(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "list_my_claims", "arguments": "{}"},
                            }
                        ],
                    }
                ),
            ),
            httpx.Response(200, json=_completion({"role": "assistant", "content": "You have 1 claim."})),
        ]
    )
    llm = _client(rec)
    first = await llm.complete([{"role": "user", "content": "claims?"}], TOOL_SPECS)
    assert first.tool_calls == [ToolCall("call_1", "list_my_claims", {})]
    msg = first.as_message()
    assert msg["tool_calls"][0]["function"] == {"name": "list_my_claims", "arguments": "{}"}
    second = await llm.complete(
        [msg, {"role": "tool", "tool_call_id": "call_1", "content": "{}"}], TOOL_SPECS
    )
    assert second.content == "You have 1 claim."

    req = rec.requests[0]
    assert str(req.url) == "https://res.openai.azure.com/openai/v1/chat/completions"
    assert req.headers["api-key"] == "k-123"
    assert "authorization" not in req.headers
    body = json.loads(req.content)
    assert body["model"] == "gpt-4.1-mini"
    assert body["tool_choice"] == "auto"
    assert len(body["tools"]) == len(TOOL_SPECS)
    assert "max_completion_tokens" in body and "temperature" not in body


async def test_no_tools_omits_tool_choice() -> None:
    rec = Recorder([httpx.Response(200, json=_completion({"role": "assistant", "content": "hi"}))])
    await _client(rec).complete([{"role": "user", "content": "hi"}], [])
    body = json.loads(rec.requests[0].content)
    assert "tools" not in body and "tool_choice" not in body


async def test_bad_tool_arguments_become_empty_dict() -> None:
    call = {"id": "c", "type": "function", "function": {"name": "get_claim", "arguments": "{not json"}}
    rec = Recorder([httpx.Response(200, json=_completion({"content": None, "tool_calls": [call]}))])
    reply = await _client(rec).complete([], TOOL_SPECS)
    assert reply.tool_calls[0].arguments == {}


async def test_retries_429_and_5xx_then_succeeds() -> None:
    rec = Recorder(
        [
            httpx.Response(429, headers={"retry-after": "1"}),
            httpx.ConnectError("boom"),
            httpx.Response(200, json=_completion({"content": "ok"})),
        ]
    )
    reply = await _client(rec).complete([], [])
    assert reply.content == "ok"
    assert len(rec.requests) == 3


async def test_gives_up_after_retries() -> None:
    rec = Recorder([httpx.Response(503), httpx.Response(503), httpx.Response(503)])
    with pytest.raises(AppError) as e:
        await _client(rec).complete([], [])
    assert e.value.status == 503 and e.value.code == "DEPENDENCY_UNAVAILABLE"


async def test_transport_error_exhausted() -> None:
    rec = Recorder([httpx.ConnectError("x")] * 3)
    with pytest.raises(AppError) as e:
        await _client(rec).complete([], [])
    assert e.value.status == 503


async def test_auth_error_is_503_without_retry() -> None:
    rec = Recorder([httpx.Response(401, json={"error": {"code": "401"}})])
    with pytest.raises(AppError):
        await _client(rec).complete([], [])
    assert len(rec.requests) == 1


async def test_malformed_body_is_503() -> None:
    rec = Recorder([httpx.Response(200, json={"unexpected": True})])
    with pytest.raises(AppError):
        await _client(rec).complete([], [])


async def test_content_filter_becomes_polite_reply() -> None:
    rec = Recorder([httpx.Response(400, json={"error": {"code": "content_filter", "message": "x"}})])
    reply = await _client(rec).complete([], [])
    assert reply.content and "can't help" in reply.content


# --------------------------------------------------------------------- local fallback


@pytest.mark.parametrize(
    ("question", "tools"),
    [
        ("What's the status of my claim?", ["list_my_claims"]),
        ("claim c1a10000-0000-4000-8000-0000000000a1 status", ["get_claim"]),
        ("show my policies", ["list_my_policies"]),
        ("details of policy 0b1c0000-0000-4000-8000-0000000000a1", ["get_policy"]),
        ("when is my renewal?", ["list_my_policies"]),
        ("did my payment go through?", ["list_my_payments"]),
        ("compare health plans and prices", ["list_plans", "search_knowledge"]),
        ("Please cancel my policy", ["propose_support_task"]),
        ("I want a refund", ["propose_support_task"]),
        ("I want to talk to a human", ["propose_support_task"]),
        ("change my address please", ["propose_support_task"]),
        ("What is the waiting period for pre-existing diseases?", ["search_knowledge"]),
        ("what does my policy cover for maternity?", ["search_knowledge"]),
    ],
)
def test_local_routing(question: str, tools: list[str]) -> None:
    assert [c.name for c in LocalChatModel.route(question)] == tools


@pytest.mark.parametrize(
    ("question", "task_type"),
    [
        ("cancel my policy", "CANCEL_POLICY"),
        ("refund please", "REFUND_REQUEST"),
        ("I want to dispute the claim decision", "CLAIM_DISPUTE"),
        ("update my nominee details", "UPDATE_DETAILS"),
        ("can someone call me back - talk to a person", "HUMAN_CALLBACK"),
    ],
)
def test_local_task_type(question: str, task_type: str) -> None:
    (call,) = LocalChatModel.route(question)
    assert call.arguments["type"] == task_type


def test_local_plans_product_filter() -> None:
    calls = LocalChatModel.route("price of motor plans")
    assert calls[0].arguments == {"productType": "MOTOR"}


async def test_local_model_tool_then_summary() -> None:
    model = LocalChatModel()
    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "my claims"},
    ]
    first = await model.complete(msgs, TOOL_SPECS)
    assert first.content is None and first.tool_calls[0].name == "list_my_claims"
    msgs.append(first.as_message())
    result = {
        "items": [{"claimNumber": "CLM-2026-000042", "status": "UNDER_REVIEW", "claimedAmount": 2500000}]
    }
    msgs.append({"role": "tool", "tool_call_id": first.tool_calls[0].id, "content": json.dumps(result)})
    second = await model.complete(msgs, TOOL_SPECS)
    assert second.content == "Your claims:\n• CLM-2026-000042 — UNDER_REVIEW — ₹25,000"


async def test_local_model_without_matching_tools_answers_text() -> None:
    reply = await LocalChatModel().complete([{"role": "user", "content": "hello"}], [])
    assert reply.content and not reply.tool_calls


def _summary(tool: str, result: dict[str, Any]) -> str:
    return LocalChatModel._describe(tool, result)


@pytest.mark.parametrize(
    ("tool", "result", "needle"),
    [
        ("list_my_claims", {"error": "UNAVAILABLE"}, "temporarily unavailable"),
        ("get_claim", {"error": "NOT_FOUND"}, "couldn't find"),
        ("list_my_claims", {"items": []}, "no claims"),
        ("list_my_policies", {"items": []}, "no policies"),
        ("search_knowledge", {"results": []}, "couldn't find this"),
        ("search_knowledge", {"results": [{"title": "FAQ", "content": "Yes."}]}, "“FAQ”: Yes."),
        ("propose_support_task", {"task": {"id": "t1", "type": "CANCEL_POLICY"}}, "A human will review"),
        ("list_plans", {"items": [{"name": "Health Secure", "startingPremium": 1076569}]}, "from ₹10,765.69"),
        ("get_policy", {"policyNumber": "POL-HEALTH-2026-000123", "planName": "Silver"}, "Silver"),
    ],
)
def test_local_descriptions(tool: str, result: dict[str, Any], needle: str) -> None:
    assert needle in _summary(tool, result)


def test_model_reply_without_tools_message() -> None:
    assert ModelReply("x").as_message() == {"role": "assistant", "content": "x"}
