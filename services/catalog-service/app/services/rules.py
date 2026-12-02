"""Plan / premium-rule validation (BR-4..BR-8) and rule-change detection (BR-9). Pure functions.

400 VALIDATION_ERROR: basis mismatch (BR-4), terms/add-ons (BR-7), coverage limits (BR-8).
422 INVALID_BANDS: band ranges/overlaps (BR-5), sum-insured options vs bands (BR-6).
"""

import json
from typing import Any

from app.core import errors

BASIS_BY_TYPE = {"HEALTH": "AGE", "LIFE": "AGE", "MOTOR": "VEHICLE_AGE"}
RISK_RANGE = {"AGE": (0, 100), "VEHICLE_AGE": (0, 30)}
ALLOWED_TERMS = {12, 24, 36}


def _overlaps(bands: list[dict[str, Any]], lo: str, hi: str, field: str) -> list[dict[str, str]]:
    ordered = sorted(((b[lo], b[hi], i) for i, b in enumerate(bands)), key=lambda t: t[0])
    return [
        {"field": field, "issue": f"bands {ordered[k - 1][2]} and {ordered[k][2]} overlap"}
        for k in range(1, len(ordered))
        if ordered[k][0] <= ordered[k - 1][1]  # inclusive bounds
    ]


def validate_premium_rule(
    product_type: str, rule: dict[str, Any], sum_insured_options: list[int] | None
) -> None:
    expected = BASIS_BY_TYPE[product_type]
    if rule["riskFactorBasis"] != expected:
        raise errors.validation(
            [
                {
                    "field": "premiumRule.riskFactorBasis",
                    "issue": f"{product_type} products must use {expected}",
                }
            ]
        )

    issues: list[dict[str, str]] = []
    range_lo, range_hi = RISK_RANGE[rule["riskFactorBasis"]]
    for i, b in enumerate(rule["riskBands"]):
        if b["min"] > b["max"]:
            issues.append({"field": f"premiumRule.riskBands[{i}]", "issue": "min must be <= max"})
        if b["min"] < range_lo or b["max"] > range_hi:
            issues.append(
                {"field": f"premiumRule.riskBands[{i}]", "issue": f"must be within {range_lo}-{range_hi}"}
            )
    for i, b in enumerate(rule["sumInsuredBands"]):
        if b["minPaise"] > b["maxPaise"]:
            issues.append(
                {"field": f"premiumRule.sumInsuredBands[{i}]", "issue": "minPaise must be <= maxPaise"}
            )
    issues += _overlaps(rule["riskBands"], "min", "max", "premiumRule.riskBands")
    issues += _overlaps(rule["sumInsuredBands"], "minPaise", "maxPaise", "premiumRule.sumInsuredBands")

    if sum_insured_options is not None:
        if len(set(sum_insured_options)) != len(sum_insured_options):
            issues.append({"field": "sumInsuredOptions", "issue": "values must be unique"})
        for i, opt in enumerate(sum_insured_options):
            n = sum(1 for b in rule["sumInsuredBands"] if b["minPaise"] <= opt <= b["maxPaise"])
            if n != 1:
                issues.append(
                    {
                        "field": f"sumInsuredOptions[{i}]",
                        "issue": f"must fall inside exactly one band (found {n})",
                    }
                )
    if issues:
        raise errors.invalid_bands(issues)


def validate_plan(product_type: str, plan: dict[str, Any]) -> None:
    issues: list[dict[str, str]] = []
    terms = plan["termOptionsMonths"]
    for i, t in enumerate(terms):
        if t not in ALLOWED_TERMS:
            issues.append({"field": f"termOptionsMonths[{i}]", "issue": "must be 12, 24 or 36"})
    if len(set(terms)) != len(terms):
        issues.append({"field": "termOptionsMonths", "issue": "values must be unique"})
    codes = [a["code"] for a in plan.get("addOns") or []]
    if len(set(codes)) != len(codes):
        issues.append({"field": "addOns", "issue": "add-on codes must be unique"})
    max_si = max(plan["sumInsuredOptions"])
    for i, c in enumerate(plan["coverage"]):
        if c["limit"] > max_si:
            issues.append(
                {"field": f"coverage[{i}].limit", "issue": "must not exceed the largest sum insured option"}
            )
    if issues:
        raise errors.validation(issues)
    validate_premium_rule(product_type, plan["premiumRule"], plan["sumInsuredOptions"])


def rule_changed(stored: dict[str, Any], incoming: dict[str, Any]) -> bool:
    """BR-9: compare pricing-relevant fields explicitly (never version/effectiveFrom or key order)."""

    def fingerprint(r: dict[str, Any]) -> str:
        return json.dumps(
            [
                r["baseRatePerLakh"],
                r["riskFactorBasis"],
                float(r["taxRate"]),
                [[b["min"], b["max"], float(b["factor"])] for b in r["riskBands"]],
                [[b["minPaise"], b["maxPaise"], float(b["factor"])] for b in r["sumInsuredBands"]],
            ]
        )

    return fingerprint(stored) != fingerprint(incoming)
