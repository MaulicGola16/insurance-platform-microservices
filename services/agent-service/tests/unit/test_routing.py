"""Router (BR-12): deterministic keyword routing and the LLM router's fallback."""

from typing import Any

import pytest

from app.services.graph.routing import LlmRouter, Route, keyword_route, keyword_router


@pytest.mark.parametrize(
    ("message", "agents"),
    [
        ("What is the waiting period for pre-existing diseases?", ["KNOWLEDGE"]),
        ("what does my policy cover for maternity?", ["KNOWLEDGE"]),
        ("show my policies", ["POLICY_SERVICING"]),
        ("when is my renewal", ["POLICY_SERVICING"]),
        ("list my payments", ["POLICY_SERVICING"]),
        ("Please cancel my policy", ["POLICY_SERVICING"]),
        ("I want a refund", ["POLICY_SERVICING"]),
        ("change my address please", ["POLICY_SERVICING"]),
        ("I want to talk to a human", ["POLICY_SERVICING"]),
        ("What's the status of my claim?", ["CLAIMS_HELP"]),
        ("I want to dispute the decision", ["CLAIMS_HELP"]),
        ("cancel my claim please", ["CLAIMS_HELP"]),
        ("compare health plans", ["PLAN_ADVISOR"]),
        ("how much does a motor plan cost", ["PLAN_ADVISOR"]),
        ("hello", ["KNOWLEDGE"]),
    ],
)
def test_keyword_route(message: str, agents: list[str]) -> None:
    assert keyword_route(message) == agents


async def test_keyword_router_is_async_wrapper() -> None:
    assert await keyword_router("my claims", []) == ["CLAIMS_HELP"]


class _Structured:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.seen: list[Any] = []

    async def ainvoke(self, messages: list[Any]) -> Any:
        self.seen.append(messages)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _FakeModel:
    def __init__(self, result: Any) -> None:
        self.structured = _Structured(result)
        self.kwargs: dict[str, Any] = {}

    def with_structured_output(self, schema: Any, **kwargs: Any) -> _Structured:
        assert schema is Route
        self.kwargs = kwargs
        return self.structured


async def test_llm_router_uses_structured_output_and_dedupes() -> None:
    model = _FakeModel(Route(agents=["POLICY_SERVICING", "KNOWLEDGE"]))
    router = LlmRouter(model)  # type: ignore[arg-type]
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    assert await router("does my policy cover dental?", history) == ["POLICY_SERVICING", "KNOWLEDGE"]
    assert model.kwargs == {"method": "json_schema", "strict": True}
    prompt = model.structured.seen[0][1].content
    assert "user: hi" in prompt and "does my policy cover dental?" in prompt


@pytest.mark.parametrize("result", [RuntimeError("model down"), {"agents": []}, None])
async def test_llm_router_falls_back_to_keywords(result: Any) -> None:
    router = LlmRouter(_FakeModel(result))  # type: ignore[arg-type]
    assert await router("status of my claim", []) == ["CLAIMS_HELP"]


def test_route_schema_limits() -> None:
    with pytest.raises(ValueError):
        Route(agents=[])
    with pytest.raises(ValueError):
        Route(agents=["KNOWLEDGE", "CLAIMS_HELP", "PLAN_ADVISOR"])
