"""BR-11 indicative starting premium, using the same rounding steps as quote-service (exact Decimal,
half-up): round(base) → round(base x lowestRisk x siFactor) → round(tax).
Indicative only — quote-service is authoritative."""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

PAISE_PER_LAKH = Decimal(10_000_000)


def dec(value: Any) -> Decimal:
    return Decimal(str(value))


def round_half_up(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def indicative_premium(plan: dict[str, Any]) -> int | None:
    rule = plan["premiumRule"]
    min_si = min(plan["sumInsuredOptions"])
    band = next((b for b in rule["sumInsuredBands"] if b["minPaise"] <= min_si <= b["maxPaise"]), None)
    if band is None:
        return None
    lowest_risk = min(dec(b["factor"]) for b in rule["riskBands"])
    base = round_half_up(dec(rule["baseRatePerLakh"]) * Decimal(min_si) / PAISE_PER_LAKH)
    subtotal = round_half_up(Decimal(base) * lowest_risk * dec(band["factor"]))
    tax = round_half_up(Decimal(subtotal) * dec(rule["taxRate"]))
    return subtotal + tax


def starting_premium(plans: list[dict[str, Any]]) -> int | None:
    values = [v for v in (indicative_premium(p) for p in plans) if v is not None]
    return min(values) if values else None
