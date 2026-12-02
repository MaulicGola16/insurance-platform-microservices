"""pricing.calculate — BR-2..BR-4 (T-25, T-26). Pure function, no I/O."""

import copy
import json
from decimal import Decimal

import pytest

from app.core.errors import AppError
from app.services.pricing import PricingInput, calculate, round_half_up
from tests.conftest import CATALOG_FIXTURE, MOTOR_PLAN, catalog_plans

PLAN = json.loads(CATALOG_FIXTURE.read_text(encoding="utf-8"))


def price(plan=PLAN, si=50_000_000, term=12, age=40, vehicle=None, add_ons=("ROOM_RENT_WAIVER",)):
    return calculate(plan, PricingInput(si, term, age, vehicle, list(add_ons)))


def test_worked_example_12_months():
    b = price()
    assert b == {
        "basePremium": 617_285,
        "riskFactor": 1.3,
        "sumInsuredFactor": 0.95,
        "addOnsTotal": 150_000,
        "termMultiplier": 1.0,
        "subtotal": 912_347,
        "taxRate": 0.18,
        "tax": 164_222,
        "total": 1_076_569,
    }


def test_worked_example_24_months():
    b = price(term=24)
    assert (b["subtotal"], b["tax"], b["total"]) == (1_824_694, 328_445, 2_153_139)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0.5", 1), ("1.5", 2), ("2.5", 3), ("2.4999", 2), ("164222.46", 164222), ("912346.975", 912347)],
)
def test_round_half_up_never_bankers(value, expected):
    assert round_half_up(Decimal(value)) == expected


@pytest.mark.parametrize(
    ("age", "factor"), [(18, 1.0), (35, 1.0), (36, 1.3), (45, 1.3), (46, 1.8), (75, 2.6)]
)
def test_band_edges_are_inclusive(age, factor):
    assert price(age=age)["riskFactor"] == factor


@pytest.mark.parametrize("age", [17, 76, 0, 100])
def test_outside_every_band_is_not_insurable(age):
    with pytest.raises(AppError) as e:
        price(age=age)
    assert (e.value.status, e.value.code) == (422, "NOT_INSURABLE")


def test_ac4_age_70_on_plan_whose_bands_stop_at_65():
    plan = copy.deepcopy(PLAN)
    plan["premiumRule"]["riskBands"] = [{"min": 18, "max": 65, "factor": 1.0}]
    with pytest.raises(AppError) as e:
        price(plan=plan, age=70)
    assert e.value.code == "NOT_INSURABLE"


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"si": 40_000_000}, "INVALID_SUM_INSURED"),
        ({"term": 36, "plan": {**PLAN, "termOptionsMonths": [12, 24]}}, "INVALID_TERM"),
        ({"add_ons": ("NOPE",)}, "UNKNOWN_ADDON"),
    ],
)
def test_option_validation(kwargs, code):
    with pytest.raises(AppError) as e:
        price(**kwargs)
    assert (e.value.status, e.value.code) == (422, code)


def test_missing_risk_input_is_400():
    with pytest.raises(AppError) as e:
        price(age=None)
    assert (e.value.status, e.value.code, e.value.details[0]["field"]) == (400, "VALIDATION_ERROR", "age")


def test_vehicle_age_basis_uses_vehicle_age():
    motor = catalog_plans()[MOTOR_PLAN]
    b = price(plan=motor, si=30_000_000, age=None, vehicle=8, add_ons=())
    # base = 250000 x 3 = 750000; x 1.35 x 1.0 = 1,012,500; tax 182,250
    assert (b["basePremium"], b["riskFactor"], b["subtotal"], b["total"]) == (
        750_000,
        1.35,
        1_012_500,
        1_194_750,
    )
    with pytest.raises(AppError) as e:
        price(plan=motor, si=30_000_000, age=40, vehicle=None, add_ons=())
    assert e.value.details[0]["field"] == "vehicleAgeYears"


def test_duplicate_add_on_codes_are_charged_once():
    assert price(add_ons=("ROOM_RENT_WAIVER", "ROOM_RENT_WAIVER"))["addOnsTotal"] == 150_000


def test_no_add_ons():
    b = price(add_ons=())
    assert b["addOnsTotal"] == 0
    assert b["subtotal"] == 762_347  # 762,346.975 → half-up
