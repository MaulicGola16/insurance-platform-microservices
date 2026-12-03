"""HTTP tests on real PostgreSQL — ported from the original Node suite. AC1-AC8 + error table."""

import asyncio
import json
import uuid

import httpx
import pytest
from openapi_core import OpenAPI
from openapi_core.testing import MockRequest, MockResponse
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app.models.catalog import ProductRow
from app.seed_data import SEED_IDS
from app.services.seeding import seed_catalog
from tests.conftest import SERVICE_DIR, health_plan_body

SPEC = OpenAPI.from_file_path(
    str(SERVICE_DIR.parents[1] / "specs" / "contracts" / "openapi" / "catalog.yaml")
)
FIXTURE = SERVICE_DIR / "tests" / "fixtures" / "plan-detail.health-silver.json"
NEW_PRODUCT = {
    "code": "HEALTH-FAMILY",
    "type": "HEALTH",
    "name": "Family Floater",
    "description": "For families",
}


def assert_contract(resp: httpx.Response) -> None:
    req = MockRequest("http://localhost:3002", resp.request.method.lower(), resp.request.url.path)
    SPEC.validate_response(
        req, MockResponse(resp.content, status_code=resp.status_code, content_type="application/json")
    )


async def set_active(ctx, code: str, active: bool) -> None:
    async with ctx.engine.begin() as conn:
        await conn.execute(update(ProductRow).where(ProductRow.code == code).values(active=active))


async def current_plan_body(ctx, plan_id: str) -> dict:
    """Current plan as a valid PUT body (response-only fields removed)."""
    body = (await ctx.client.get(f"/catalog/plans/{plan_id}", headers=ctx.auth())).json()
    for k in ("planId", "productId", "productType"):
        body.pop(k)
    body["premiumRule"].pop("version")
    body["premiumRule"].pop("effectiveFrom")
    return body


# ------------------------------------------------------------------ public browsing
async def test_ac1_type_filter_returns_active_products_with_starting_premium(ctx):
    await set_active(ctx, "MOTOR-SHIELD", False)
    res = await ctx.client.get("/catalog/products?type=HEALTH")
    assert res.status_code == 200
    assert_contract(res)
    items = res.json()["items"]
    assert [p["code"] for p in items] == ["HEALTH-SECURE"]
    assert isinstance(items[0]["startingPremium"], int)
    assert items[0]["planCount"] == 2
    every = (await ctx.client.get("/catalog/products")).json()["items"]
    assert sorted(p["code"] for p in every) == ["HEALTH-SECURE", "LIFE-TERM"]


async def test_br11_starting_premium_is_cheapest_indicative_plan(ctx):
    # base round(123457 x 3) = 370371; x 1.0 x 0.95 = 351852.45 → 351852; tax 63333.36 → 63333
    res = await ctx.client.get(f"/catalog/products/{SEED_IDS['healthProduct']}")
    assert res.json()["startingPremium"] == 351_852 + 63_333


async def test_pagination_and_size_cap(ctx):
    page = (await ctx.client.get("/catalog/products?page=1&size=2")).json()
    assert (page["page"], page["size"], page["total"], len(page["items"])) == (1, 2, 3, 1)
    too_big = await ctx.client.get("/catalog/products?size=101")
    assert (too_big.status_code, too_big.json()["code"]) == (400, "VALIDATION_ERROR")
    unknown = await ctx.client.get("/catalog/products?colour=red")
    assert unknown.status_code == 400


async def test_product_detail_hides_inactive_plans_and_premium_rules(ctx):
    body = {**(await current_plan_body(ctx, SEED_IDS["healthGold"])), "active": False}
    assert (
        await ctx.client.put(f"/catalog/plans/{SEED_IDS['healthGold']}", json=body, headers=ctx.auth())
    ).status_code == 200
    res = await ctx.client.get(f"/catalog/products/{SEED_IDS['healthProduct']}")
    assert res.status_code == 200
    assert_contract(res)
    plans = res.json()["plans"]
    assert [p["planId"] for p in plans] == [SEED_IDS["healthSilver"]]
    assert "premiumRule" not in plans[0]
    assert "version" not in res.json()


async def test_plan_detail_matches_shared_fixture_for_quote_service(ctx):
    res = await ctx.client.get(f"/catalog/plans/{SEED_IDS['healthSilver']}")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "public, max-age=30"
    assert_contract(res)
    assert res.json() == json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert list(res.json()) == list(json.loads(FIXTURE.read_text(encoding="utf-8")))  # same key order


async def test_unknown_or_malformed_ids_are_404(ctx):
    missing = await ctx.client.get(f"/catalog/products/{uuid.uuid4()}")
    malformed = await ctx.client.get("/catalog/products/not-a-uuid")
    plan = await ctx.client.get(f"/catalog/plans/{uuid.uuid4()}")
    assert [r.status_code for r in (missing, malformed, plan)] == [404, 404, 404]
    assert plan.json()["code"] == "NOT_FOUND"
    assert plan.json()["correlationId"]


async def test_unknown_route_uses_error_shape(ctx):
    res = await ctx.client.get("/nope")
    assert (res.status_code, res.json()["code"]) == (404, "NOT_FOUND")


# ------------------------------------------------------------------ visibility (BR-2, BR-3)
async def test_ac2_inactive_plan_hidden_from_visitors_visible_to_admin(ctx):
    body = {**(await current_plan_body(ctx, SEED_IDS["healthGold"])), "active": False}
    await ctx.client.put(f"/catalog/plans/{SEED_IDS['healthGold']}", json=body, headers=ctx.auth())
    visitor = await ctx.client.get(f"/catalog/plans/{SEED_IDS['healthGold']}")
    customer = await ctx.client.get(f"/catalog/plans/{SEED_IDS['healthGold']}", headers=ctx.auth("CUSTOMER"))
    admin = await ctx.client.get(f"/catalog/plans/{SEED_IDS['healthGold']}", headers=ctx.auth())
    assert (visitor.status_code, customer.status_code, admin.status_code) == (404, 404, 200)
    assert admin.json()["active"] is False
    assert admin.headers["cache-control"] == "no-store"


async def test_ac8_active_plan_of_deactivated_product_is_404(ctx):
    off = await ctx.client.patch(
        f"/catalog/products/{SEED_IDS['healthProduct']}/status", json={"active": False}, headers=ctx.auth()
    )
    assert (off.status_code, off.json()["active"]) == (200, False)
    plan = await ctx.client.get(f"/catalog/plans/{SEED_IDS['healthSilver']}")
    product = await ctx.client.get(f"/catalog/products/{SEED_IDS['healthProduct']}")
    assert [plan.status_code, product.status_code] == [404, 404]


async def test_include_inactive_is_admin_only(ctx):
    await set_active(ctx, "LIFE-TERM", False)
    visitor = await ctx.client.get("/catalog/products?includeInactive=true")
    admin = await ctx.client.get("/catalog/products?includeInactive=true", headers=ctx.auth())
    assert (visitor.json()["total"], admin.json()["total"]) == (2, 3)


# ------------------------------------------------------------------ ADMIN product management
async def test_create_product(ctx):
    res = await ctx.client.post("/catalog/products", json=NEW_PRODUCT, headers=ctx.auth())
    assert res.status_code == 201
    assert_contract(res)
    body = res.json()
    assert (body["code"], body["active"], body["planCount"], body["plans"]) == ("HEALTH-FAMILY", True, 0, [])
    assert uuid.UUID(body["id"])
    assert "startingPremium" not in body


async def test_ac3_duplicate_code_is_409(ctx):
    res = await ctx.client.post(
        "/catalog/products", json={**NEW_PRODUCT, "code": "HEALTH-SECURE"}, headers=ctx.auth()
    )
    assert (res.status_code, res.json()["code"]) == (409, "PRODUCT_CODE_TAKEN")


async def test_ac7_customer_cannot_write_and_anonymous_is_401(ctx):
    customer = await ctx.client.post("/catalog/products", json=NEW_PRODUCT, headers=ctx.auth("CUSTOMER"))
    anonymous = await ctx.client.post("/catalog/products", json=NEW_PRODUCT)
    assert (customer.status_code, customer.json()["code"], anonymous.status_code) == (403, "FORBIDDEN", 401)
    listing = await ctx.client.get("/catalog/products?includeInactive=true", headers=ctx.auth())
    assert "HEALTH-FAMILY" not in [p["code"] for p in listing.json()["items"]]


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"code": "lower-case"}, "code"),
        ({"type": "PET"}, "type"),
        ({"premium": 1}, "premium"),
        ({"name": 5}, "name"),
    ],
)
async def test_product_validation(ctx, override, field):
    res = await ctx.client.post("/catalog/products", json={**NEW_PRODUCT, **override}, headers=ctx.auth())
    assert res.status_code == 400
    assert field in [d["field"] for d in res.json()["details"]]


async def test_br1_code_and_type_are_immutable(ctx):
    pid = SEED_IDS["healthProduct"]
    ok = await ctx.client.put(
        f"/catalog/products/{pid}",
        headers=ctx.auth(),
        json={"code": "HEALTH-SECURE", "type": "HEALTH", "name": "Health Secure 2"},
    )
    assert (ok.status_code, ok.json()["name"]) == (200, "Health Secure 2")
    assert_contract(ok)
    bad = await ctx.client.put(
        f"/catalog/products/{pid}",
        headers=ctx.auth(),
        json={"code": "HEALTH-OTHER", "type": "LIFE", "name": "x"},
    )
    assert bad.status_code == 400
    assert sorted(d["field"] for d in bad.json()["details"]) == ["code", "type"]


async def test_br10_deactivate_keeps_data(ctx):
    path = f"/catalog/products/{SEED_IDS['lifeProduct']}/status"
    assert (await ctx.client.patch(path, json={"active": False}, headers=ctx.auth())).status_code == 200
    admin = await ctx.client.get("/catalog/products?includeInactive=true", headers=ctx.auth())
    assert admin.json()["total"] == 3
    assert (await ctx.client.patch(path, json={"active": True}, headers=ctx.auth())).status_code == 200
    assert (await ctx.client.get(f"/catalog/products/{SEED_IDS['lifeProduct']}")).status_code == 200


async def test_malformed_json_and_oversized_body(ctx):
    bad = await ctx.client.post(
        "/catalog/products", content=b'{"code":', headers={**ctx.auth(), "Content-Type": "application/json"}
    )
    assert (bad.status_code, bad.json()["code"]) == (400, "VALIDATION_ERROR")
    huge = await ctx.client.post(
        "/catalog/products", json={**NEW_PRODUCT, "description": "x" * 300_000}, headers=ctx.auth()
    )
    assert (huge.status_code, huge.json()["code"]) == (413, "PAYLOAD_TOO_LARGE")


# ------------------------------------------------------------------ plans & premium rules
async def test_add_plan_starts_at_version_1_with_default_tax(ctx):
    res = await ctx.client.post(
        f"/catalog/products/{SEED_IDS['healthProduct']}/plans", json=health_plan_body(), headers=ctx.auth()
    )
    assert res.status_code == 201
    assert_contract(res)
    rule = res.json()["premiumRule"]
    assert (rule["version"], rule["taxRate"], rule["effectiveFrom"]) == (1, 0.18, "2026-06-15T10:00:00.000Z")
    assert res.json()["productType"] == "HEALTH"
    product = (await ctx.client.get(f"/catalog/products/{SEED_IDS['healthProduct']}")).json()
    assert product["plans"][-1]["name"] == "Bronze"


async def test_ac4_overlapping_age_bands_are_422(ctx):
    body = health_plan_body()
    body["premiumRule"]["riskBands"] = [
        {"min": 18, "max": 35, "factor": 1},
        {"min": 30, "max": 45, "factor": 1.2},
    ]
    res = await ctx.client.post(
        f"/catalog/products/{SEED_IDS['healthProduct']}/plans", json=body, headers=ctx.auth()
    )
    assert (res.status_code, res.json()["code"]) == (422, "INVALID_BANDS")


async def test_ac5_replacing_rule_bumps_version(ctx):
    from datetime import UTC, datetime

    ctx.clock.now = datetime(2026, 7, 1, tzinfo=UTC)
    rule = {
        **(await current_plan_body(ctx, SEED_IDS["healthSilver"]))["premiumRule"],
        "baseRatePerLakh": 130_000,
    }
    res = await ctx.client.put(
        f"/catalog/plans/{SEED_IDS['healthSilver']}/premium-rule", json=rule, headers=ctx.auth()
    )
    assert res.status_code == 200
    assert_contract(res)
    assert (res.json()["version"], res.json()["baseRatePerLakh"], res.json()["effectiveFrom"]) == (
        2,
        130_000,
        "2026-07-01T00:00:00.000Z",
    )
    plan = (await ctx.client.get(f"/catalog/plans/{SEED_IDS['healthSilver']}")).json()
    assert (plan["premiumRule"]["version"], plan["premiumRule"]["baseRatePerLakh"]) == (2, 130_000)


async def test_br9_plan_update_bumps_version_only_when_rule_changes(ctx):
    body = await current_plan_body(ctx, SEED_IDS["healthSilver"])
    same = await ctx.client.put(
        f"/catalog/plans/{SEED_IDS['healthSilver']}", json={**body, "name": "Silver+"}, headers=ctx.auth()
    )
    assert (same.json()["name"], same.json()["premiumRule"]["version"]) == ("Silver+", 1)
    body["premiumRule"]["taxRate"] = 0.12
    changed = await ctx.client.put(
        f"/catalog/plans/{SEED_IDS['healthSilver']}", json=body, headers=ctx.auth()
    )
    assert (changed.json()["premiumRule"]["version"], changed.json()["premiumRule"]["taxRate"]) == (2, 0.12)
    assert_contract(changed)


async def test_ac6_motor_plan_with_age_basis_is_400(ctx):
    res = await ctx.client.post(
        f"/catalog/products/{SEED_IDS['motorProduct']}/plans", json=health_plan_body(), headers=ctx.auth()
    )
    assert (res.status_code, res.json()["code"]) == (400, "VALIDATION_ERROR")
    assert res.json()["details"][0]["field"] == "premiumRule.riskFactorBasis"


@pytest.mark.parametrize(
    ("override", "status"),
    [
        ({"termOptionsMonths": [6]}, 400),
        (
            {
                "addOns": [
                    {"code": "A", "name": "a", "pricePaise": 1},
                    {"code": "A", "name": "b", "pricePaise": 2},
                ]
            },
            400,
        ),
        ({"coverage": [{"name": "X", "limit": 60_000_000}]}, 400),
        ({"sumInsuredOptions": [200_000_000]}, 422),
        ({"sumInsuredOptions": [30_000_000.5]}, 400),
        ({"sumInsuredOptions": ["30000000"]}, 400),
    ],
)
async def test_plan_validation(ctx, override, status):
    res = await ctx.client.post(
        f"/catalog/products/{SEED_IDS['healthProduct']}/plans",
        json=health_plan_body(**override),
        headers=ctx.auth(),
    )
    assert res.status_code == status


async def test_rule_replacement_is_validated_against_plan_options(ctx):
    rule = (await current_plan_body(ctx, SEED_IDS["healthSilver"]))["premiumRule"]
    rule["sumInsuredBands"] = [{"minPaise": 1, "maxPaise": 2, "factor": 1}]
    res = await ctx.client.put(
        f"/catalog/plans/{SEED_IDS['healthSilver']}/premium-rule", json=rule, headers=ctx.auth()
    )
    assert res.status_code == 422


async def test_plan_writes_need_admin(ctx):
    res = await ctx.client.put(
        f"/catalog/plans/{SEED_IDS['healthSilver']}/premium-rule", json={}, headers=ctx.auth("AGENT")
    )
    assert (res.status_code, res.json()["code"]) == (403, "FORBIDDEN")


# ------------------------------------------------------------------ robustness
async def test_br13_concurrent_update_raises_stale_data(ctx):
    sessions = async_sessionmaker(ctx.engine, expire_on_commit=False)
    async with sessions() as a, sessions() as b:
        pa = await a.get(ProductRow, uuid.UUID(SEED_IDS["healthProduct"]))
        pb = await b.get(ProductRow, uuid.UUID(SEED_IDS["healthProduct"]))
        pa.name = "A"
        await a.commit()
        pb.name = "B"
        with pytest.raises(StaleDataError):
            await b.commit()


async def test_br13_concurrent_api_edits_one_conflicts(ctx):
    """Many simultaneous admin edits of one product: none may be silently lost — each is 200 or 409."""
    body = await current_plan_body(ctx, SEED_IDS["healthSilver"])
    results = await asyncio.gather(
        *(
            ctx.client.put(
                f"/catalog/plans/{SEED_IDS['healthSilver']}",
                json={**body, "name": f"S{i}"},
                headers=ctx.auth(),
            )
            for i in range(6)
        )
    )
    codes = {r.status_code for r in results}
    assert codes <= {200, 409}
    for r in results:
        if r.status_code == 409:
            assert r.json()["code"] == "CONCURRENT_MODIFICATION"


async def test_token_on_public_route_is_still_verified(ctx):
    junk = await ctx.client.get("/catalog/products", headers={"Authorization": "Bearer junk"})
    basic = await ctx.client.get("/catalog/products", headers={"Authorization": "Basic x"})
    assert [junk.status_code, basic.status_code] == [401, 401]
    assert junk.json()["code"] == "UNAUTHENTICATED"


async def test_jwks_outage_cached_keys_work_fresh_instance_is_503(ctx):
    headers = ctx.auth()
    await ctx.client.post("/catalog/products", json={}, headers=headers)  # warms the key cache
    ctx.jwks.down = True
    cached = await ctx.client.post("/catalog/products", json={}, headers=headers)
    assert cached.status_code == 400  # authenticated, then body validation fails
    fresh = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=ctx.make_app()), base_url="http://localhost:3002"
    )
    res = await fresh.post("/catalog/products", json={}, headers=headers)
    await fresh.aclose()
    assert (res.status_code, res.json()["code"]) == (503, "SERVICE_UNAVAILABLE")


async def test_health(ctx):
    res = await ctx.client.get("/health")
    assert (res.status_code, res.json()) == (200, {"status": "UP", "checks": {"postgres": "UP"}})
    assert res.headers["x-correlation-id"]


async def test_seed_is_idempotent_and_keeps_admin_edits(ctx):
    async with ctx.engine.begin() as conn:
        await conn.execute(update(ProductRow).where(ProductRow.code == "HEALTH-SECURE").values(name="Edited"))
    assert await seed_catalog(ctx.engine, extras=False) == 0
    res = await ctx.client.get(f"/catalog/products/{SEED_IDS['healthProduct']}")
    assert res.json()["name"] == "Edited"


async def test_extra_catalogue_seeds_valid_plans_once(ctx):
    from app.seed_data_extra import EXTRA_PRODUCTS

    assert await seed_catalog(ctx.engine) == len(EXTRA_PRODUCTS)
    assert await seed_catalog(ctx.engine) == 0
    items = (await ctx.client.get("/catalog/products?size=50")).json()["items"]
    by_type = {t: [p for p in items if p["type"] == t] for t in ("HEALTH", "MOTOR", "LIFE")}
    assert {t: len(v) for t, v in by_type.items()} == {"HEALTH": 5, "MOTOR": 4, "LIFE": 4}
    assert all(isinstance(p["startingPremium"], int) and p["startingPremium"] > 0 for p in items)
