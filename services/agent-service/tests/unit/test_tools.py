from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.security import Principal
from app.services.tools import RESULT_CAP_CHARS, ToolRunner
from tests.conftest import CLAIM_A, CUSTOMER_A, CUSTOMER_B, DOC_1, POLICY_A, Upstreams

created: list[tuple[str, str, str | None]] = []


def _principal(sub: str = CUSTOMER_A, role: str = "CUSTOMER") -> Principal:
    import jwt

    token = jwt.encode({"sub": sub, "role": role}, "x" * 32, algorithm="HS256")
    return Principal(sub=sub, role=role, token=token)


async def _create(task_type: str, summary: str, customer: str | None) -> dict[str, Any]:
    created.append((task_type, summary, customer))
    return {"id": "t-1", "type": task_type, "status": "OPEN", "summary": summary}


@pytest.fixture
def runner(upstreams: Upstreams) -> ToolRunner:
    settings = Settings(
        database_url="postgresql+asyncpg://unused",
        rag_service_url="http://rag",
        catalog_service_url="http://catalog",
        policy_service_url="http://policy",
        claims_service_url="http://claims",
        payment_service_url="http://payment",
    )
    return ToolRunner(httpx.AsyncClient(transport=httpx.MockTransport(upstreams.handler)), settings)


async def test_search_knowledge_returns_citations_and_forwards_caller_token(
    runner: ToolRunner, upstreams: Upstreams
) -> None:
    out = await runner.run("search_knowledge", {"query": "waiting period"}, _principal(), _create)
    assert out.result["results"][0]["title"] == "Health Secure policy wording"
    assert out.citations[0]["documentId"] == DOC_1
    assert upstreams.calls[-1] == ("POST", "/knowledge/search", CUSTOMER_A)


async def test_search_requires_query(runner: ToolRunner) -> None:
    assert (await runner.run("search_knowledge", {"query": " "}, _principal(), _create)).result == {
        "error": "INVALID_ARGUMENTS"
    }
    assert (await runner.run("search_knowledge", {}, _principal(), _create)).result == {
        "error": "INVALID_ARGUMENTS"
    }


async def test_list_plans_passes_type_filter(runner: ToolRunner, upstreams: Upstreams) -> None:
    out = await runner.run("list_plans", {"productType": "HEALTH"}, _principal(), _create)
    assert out.result["total"] == 2 and out.result["items"][0]["name"] == "Health Secure"


async def test_policy_tools_drop_nested_pii(runner: ToolRunner) -> None:
    listed = await runner.run("list_my_policies", {}, _principal(), _create)
    assert listed.result["items"][0]["policyNumber"] == "POL-HEALTH-2026-000123"
    assert "nominee" not in listed.result["items"][0]
    one = await runner.run("get_policy", {"policyId": POLICY_A}, _principal(), _create)
    assert one.result["status"] == "ACTIVE" and "nominee" not in one.result


async def test_other_customers_record_is_not_found(runner: ToolRunner) -> None:
    out = await runner.run("get_policy", {"policyId": POLICY_A}, _principal(CUSTOMER_B), _create)
    assert out.result == {"error": "NOT_FOUND"}


async def test_claims_and_payments(runner: ToolRunner) -> None:
    claims = await runner.run("list_my_claims", {}, _principal(), _create)
    assert claims.result["items"][0]["claimNumber"] == "CLM-2026-000042"
    claim = await runner.run("get_claim", {"claimId": CLAIM_A}, _principal(), _create)
    assert "documents" not in claim.result
    payments = await runner.run("list_my_payments", {}, _principal(), _create)
    assert payments.result["items"][0]["amount"] == 1076569


@pytest.mark.parametrize("bad", ["../internal/policies/x", "a/b", "", "x" * 65, None])
async def test_unsafe_ids_never_reach_upstream(runner: ToolRunner, upstreams: Upstreams, bad: Any) -> None:
    out = await runner.run("get_claim", {"claimId": bad}, _principal(), _create)
    assert out.result == {"error": "INVALID_ARGUMENTS"}
    assert upstreams.calls == []


async def test_service_down_is_unavailable(runner: ToolRunner, upstreams: Upstreams) -> None:
    upstreams.down.add("/claims")
    out = await runner.run("list_my_claims", {}, _principal(), _create)
    assert out.result == {"error": "UNAVAILABLE"}


async def test_upstream_status_mapping(runner: ToolRunner) -> None:
    assert ToolRunner._error(403).result == {"error": "FORBIDDEN"}  # type: ignore[union-attr]
    assert ToolRunner._error(422).result == {"error": "REQUEST_REJECTED"}  # type: ignore[union-attr]
    assert ToolRunner._error(200) is None


async def test_unknown_tool(runner: ToolRunner) -> None:
    assert (await runner.run("delete_everything", {}, _principal(), _create)).result == {
        "error": "UNKNOWN_TOOL"
    }


async def test_support_task_customer_cannot_choose_customer(runner: ToolRunner) -> None:
    created.clear()
    out = await runner.run(
        "propose_support_task",
        {"type": "CANCEL_POLICY", "summary": "cancel", "customerId": CUSTOMER_B},
        _principal(),
        _create,
    )
    assert out.task is not None and out.result["task"]["status"] == "OPEN"
    assert created == [("CANCEL_POLICY", "cancel", None)]


async def test_support_task_staff_and_bad_type(runner: ToolRunner) -> None:
    created.clear()
    await runner.run(
        "propose_support_task", {"type": "HACK", "customerId": CUSTOMER_A}, _principal("x", "AGENT"), _create
    )
    assert created[0][0] == "OTHER" and created[0][2] == CUSTOMER_A
    assert created[0][1].startswith("Customer asked")


async def test_large_lists_are_capped() -> None:
    big = {"items": [{"id": str(i), "a": "x" * 299, "b": "y" * 299} for i in range(10)], "total": 10}

    def handler(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=big)

    settings = Settings(database_url="postgresql+asyncpg://unused", payment_service_url="http://payment")
    runner = ToolRunner(httpx.AsyncClient(transport=httpx.MockTransport(handler)), settings)
    out = await runner.run("list_my_payments", {}, _principal(), _create)
    assert out.result["truncated"] is True
    import json

    assert len(json.dumps(out.result)) <= RESULT_CAP_CHARS
