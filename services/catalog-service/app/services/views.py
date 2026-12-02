"""Response mappers matching catalog.yaml. Key order and timestamp format (`YYYY-MM-DDTHH:MM:SS.mmmZ`)
match the original service so the shared PlanDetail fixture stays identical."""

from datetime import UTC, datetime
from typing import Any

from app.models.catalog import PlanRow, ProductRow
from app.services.pricing import starting_premium


def iso(dt: datetime | str) -> str:
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    dt = dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _drop_none(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


def plan_dict(plan: PlanRow) -> dict[str, Any]:
    """Internal plan shape used by rules/pricing (contract field names)."""
    return {
        "name": plan.name,
        "description": plan.description,
        "active": plan.active,
        "coverage": plan.coverage,
        "exclusions": plan.exclusions,
        "sumInsuredOptions": plan.sum_insured_options,
        "termOptionsMonths": plan.term_options_months,
        "addOns": plan.add_ons,
        "premiumRule": plan.premium_rule,
    }


def premium_rule_view(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "baseRatePerLakh": r["baseRatePerLakh"],
        "riskFactorBasis": r["riskFactorBasis"],
        "riskBands": [{"min": b["min"], "max": b["max"], "factor": b["factor"]} for b in r["riskBands"]],
        "sumInsuredBands": [
            {"minPaise": b["minPaise"], "maxPaise": b["maxPaise"], "factor": b["factor"]}
            for b in r["sumInsuredBands"]
        ],
        "taxRate": r["taxRate"],
        "version": r["version"],
        "effectiveFrom": iso(r["effectiveFrom"]),
    }


def plan_view(product: ProductRow, plan: PlanRow) -> dict[str, Any]:
    """`Plan` schema — no premium rule."""
    return _drop_none(
        {
            "planId": str(plan.plan_id),
            "productId": str(product.id),
            "name": plan.name,
            "description": plan.description,
            "active": plan.active,
            "coverage": [
                _drop_none({"name": c["name"], "limit": c["limit"], "description": c.get("description")})
                for c in plan.coverage
            ],
            "exclusions": list(plan.exclusions),
            "sumInsuredOptions": list(plan.sum_insured_options),
            "termOptionsMonths": list(plan.term_options_months),
            "addOns": [
                _drop_none(
                    {
                        "code": a["code"],
                        "name": a["name"],
                        "pricePaise": a["pricePaise"],
                        "description": a.get("description"),
                    }
                )
                for a in plan.add_ons
            ],
        }
    )


def plan_detail_view(product: ProductRow, plan: PlanRow) -> dict[str, Any]:
    """`PlanDetail` = Plan + productType + premiumRule (consumed by quote-service)."""
    return {
        **plan_view(product, plan),
        "productType": product.type,
        "premiumRule": premium_rule_view(plan.premium_rule),
    }


def product_summary_view(product: ProductRow, visible: list[PlanRow]) -> dict[str, Any]:
    return _drop_none(
        {
            "id": str(product.id),
            "code": product.code,
            "type": product.type,
            "name": product.name,
            "description": product.description,
            "active": product.active,
            "planCount": len(visible),
            "startingPremium": starting_premium([plan_dict(p) for p in visible]),
        }
    )


def product_view(product: ProductRow, visible: list[PlanRow]) -> dict[str, Any]:
    return {
        **product_summary_view(product, visible),
        "plans": [plan_view(product, p) for p in visible],
        "createdAt": iso(product.created_at),
        "updatedAt": iso(product.updated_at),
    }
