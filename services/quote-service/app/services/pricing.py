"""Premium calculation (BR-2..BR-4). Pure: no I/O, exact `Decimal` arithmetic, half-up rounding.

basePremium    = round(baseRatePerLakh x sumInsured / 1,00,00,000)      # per ₹1,00,000, in paise
annualSubtotal = basePremium x riskFactor x sumInsuredFactor + Σ addOn.pricePaise
subtotal       = round(annualSubtotal x termMonths / 12)
tax            = round(subtotal x taxRate)
total          = subtotal + tax
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core.errors import AppError, validation

PAISE_PER_LAKH = Decimal(10_000_000)


def dec(value: Any) -> Decimal:
    """JSON numbers arrive as int/float; go through str() so 1.3 stays exactly 1.3."""
    return Decimal(str(value))


def round_half_up(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class PricingInput:
    sum_insured: int
    term_months: int
    age: int | None
    vehicle_age_years: int | None
    add_ons: list[str]


def _band_factor(bands: list[dict[str, Any]], value: int, lo: str, hi: str) -> Decimal | None:
    for band in bands:
        if band[lo] <= value <= band[hi]:
            return dec(band["factor"])
    return None


def calculate(plan: dict[str, Any], inp: PricingInput) -> dict[str, Any]:
    """Returns the PremiumBreakdown dict. Raises AppError for BR-3/BR-4 violations."""
    rule = plan["premiumRule"]
    basis = rule["riskFactorBasis"]
    risk_value = inp.age if basis == "AGE" else inp.vehicle_age_years
    if risk_value is None:
        field = "age" if basis == "AGE" else "vehicleAgeYears"
        raise validation(field, f"required for plans rated by {basis}")

    if inp.sum_insured not in plan["sumInsuredOptions"]:
        raise AppError(422, "INVALID_SUM_INSURED", "sumInsured is not one of the plan's options")
    if inp.term_months not in plan["termOptionsMonths"]:
        raise AppError(422, "INVALID_TERM", "termMonths is not one of the plan's options")
    prices = {a["code"]: a["pricePaise"] for a in plan.get("addOns", [])}
    unknown = [c for c in inp.add_ons if c not in prices]
    if unknown:
        raise AppError(422, "UNKNOWN_ADDON", f"Unknown add-on code(s): {', '.join(sorted(set(unknown)))}")

    risk = _band_factor(rule["riskBands"], risk_value, "min", "max")
    si_factor = _band_factor(rule["sumInsuredBands"], inp.sum_insured, "minPaise", "maxPaise")
    if risk is None or si_factor is None:
        raise AppError(422, "NOT_INSURABLE", "Inputs fall outside the plan's rating bands")

    base = round_half_up(dec(rule["baseRatePerLakh"]) * Decimal(inp.sum_insured) / PAISE_PER_LAKH)
    add_ons_total = sum((prices[c] for c in dict.fromkeys(inp.add_ons)), 0)  # duplicates count once
    annual = Decimal(base) * risk * si_factor + Decimal(add_ons_total)
    term_multiplier = Decimal(inp.term_months) / Decimal(12)
    subtotal = round_half_up(annual * term_multiplier)
    tax_rate = dec(rule["taxRate"])
    tax = round_half_up(Decimal(subtotal) * tax_rate)
    return {
        "basePremium": base,
        "riskFactor": float(risk),
        "sumInsuredFactor": float(si_factor),
        "addOnsTotal": add_ons_total,
        "termMultiplier": float(term_multiplier),
        "subtotal": subtotal,
        "taxRate": float(tax_rate),
        "tax": tax,
        "total": subtotal + tax,
    }
