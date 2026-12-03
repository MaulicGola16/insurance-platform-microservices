"""BR-16 (ADR-0008): only customers with VERIFIED KYC can file a claim; kyc-service down -> fail closed."""

from datetime import timedelta
from typing import Any

from tests.conftest import CUSTOMER, HEALTH_POLICY, TODAY

BODY = {"policyId": HEALTH_POLICY, "incidentDate": str(TODAY - timedelta(days=2)), "claimedAmount": 100_000,
        "description": "Hospital visit after a fall."}


async def test_unverified_customer_cannot_file(ctx: Any) -> None:
    ctx.upstreams.unverified.add(CUSTOMER)
    resp = await ctx.client.post("/claims", json=BODY, headers=ctx.customer)
    assert (resp.status_code, resp.json()["detail"]) == (409, "KYC_NOT_VERIFIED")
    listed = await ctx.client.get("/claims", headers=ctx.customer)
    assert listed.json()["total"] == 0


async def test_verified_customer_files(ctx: Any) -> None:
    assert (await ctx.client.post("/claims", json=BODY, headers=ctx.customer)).status_code == 201


async def test_kyc_service_down_fails_closed(ctx: Any) -> None:
    ctx.upstreams.kyc_down = True
    resp = await ctx.client.post("/claims", json=BODY, headers=ctx.customer)
    assert (resp.status_code, resp.json()["detail"]) == (503, "KYC_SERVICE_UNAVAILABLE")


async def test_gate_disabled_without_kyc_url(ctx: Any) -> None:
    ctx.upstreams.unverified.add(CUSTOMER)
    ctx.app.state.kyc.kyc_url = ""
    assert (await ctx.client.post("/claims", json=BODY, headers=ctx.customer)).status_code == 201
