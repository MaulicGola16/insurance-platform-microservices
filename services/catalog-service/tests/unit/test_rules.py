"""Pure rules: band validation (BR-4..BR-8), rule changes (BR-9), starting premium (BR-11), config."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError
from app.seed_data import SEED_PRODUCTS
from app.services.pricing import indicative_premium, round_half_up, starting_premium
from app.services.rules import rule_changed, validate_plan, validate_premium_rule
from app.services.views import iso


def rule(**overrides):
    r = {
        "baseRatePerLakh": 100_000,
        "riskFactorBasis": "AGE",
        "riskBands": [{"min": 18, "max": 35, "factor": 1}, {"min": 36, "max": 60, "factor": 1.5}],
        "sumInsuredBands": [{"minPaise": 10_000_000, "maxPaise": 100_000_000, "factor": 1}],
        "taxRate": 0.18,
    }
    r.update(overrides)
    return r


def outcome(fn) -> str:
    try:
        fn()
    except AppError as e:
        return f"{e.status} {e.code}"
    return "OK"


@pytest.mark.parametrize(
    ("ptype", "r", "expected"),
    [
        ("HEALTH", rule(), "OK"),
        (
            "HEALTH",
            rule(riskBands=[{"min": 18, "max": 30, "factor": 1}, {"min": 40, "max": 50, "factor": 2}]),
            "OK",
        ),
        (
            "HEALTH",
            rule(riskBands=[{"min": 18, "max": 35, "factor": 1}, {"min": 35, "max": 50, "factor": 2}]),
            "422 INVALID_BANDS",
        ),
        ("HEALTH", rule(riskBands=[{"min": 40, "max": 30, "factor": 1}]), "422 INVALID_BANDS"),
        ("LIFE", rule(riskBands=[{"min": 18, "max": 101, "factor": 1}]), "422 INVALID_BANDS"),
        (
            "MOTOR",
            rule(riskFactorBasis="VEHICLE_AGE", riskBands=[{"min": 0, "max": 31, "factor": 1}]),
            "422 INVALID_BANDS",
        ),
        (
            "HEALTH",
            rule(
                sumInsuredBands=[
                    {"minPaise": 1, "maxPaise": 10, "factor": 1},
                    {"minPaise": 5, "maxPaise": 20, "factor": 1},
                ]
            ),
            "422 INVALID_BANDS",
        ),
        ("HEALTH", rule(sumInsuredBands=[{"minPaise": 10, "maxPaise": 1, "factor": 1}]), "422 INVALID_BANDS"),
        ("HEALTH", rule(riskFactorBasis="VEHICLE_AGE"), "400 VALIDATION_ERROR"),
        ("MOTOR", rule(), "400 VALIDATION_ERROR"),
    ],
)
def test_validate_premium_rule(ptype, r, expected):
    assert outcome(lambda: validate_premium_rule(ptype, r, [10_000_000])) == expected


def test_br6_duplicate_or_out_of_band_options_are_422():
    assert (
        outcome(lambda: validate_premium_rule("HEALTH", rule(), [10_000_000, 10_000_000]))
        == "422 INVALID_BANDS"
    )
    assert outcome(lambda: validate_premium_rule("HEALTH", rule(), [5])) == "422 INVALID_BANDS"


def plan(**o):
    p = {
        "coverage": [{"name": "X", "limit": 10_000_000}],
        "sumInsuredOptions": [10_000_000],
        "termOptionsMonths": [12, 24],
        "addOns": [],
        "premiumRule": rule(),
    }
    p.update(o)
    return p


def test_validate_plan():
    assert outcome(lambda: validate_plan("HEALTH", plan())) == "OK"
    assert (
        outcome(lambda: validate_plan("HEALTH", plan(termOptionsMonths=[12, 12]))) == "400 VALIDATION_ERROR"
    )


def test_every_seeded_plan_is_valid():
    for p in SEED_PRODUCTS:
        for pl in p["plans"]:
            assert outcome(lambda pl=pl, p=p: validate_plan(p["type"], pl)) == "OK"


def test_rule_changed_ignores_version_and_key_order():
    stored = {**rule(), "version": 3, "effectiveFrom": "2026-01-01T00:00:00+00:00"}
    incoming = {
        **rule(),
        "riskBands": [{"factor": 1, "max": 35, "min": 18}, {"factor": 1.5, "max": 60, "min": 36}],
    }
    assert rule_changed(stored, incoming) is False
    assert rule_changed(stored, {**incoming, "taxRate": 0.12}) is True
    assert rule_changed(stored, {**incoming, "riskBands": [{"min": 18, "max": 60, "factor": 1}]}) is True
    assert rule_changed({**stored, "taxRate": 0.18}, {**incoming, "taxRate": 0.18}) is False


@pytest.mark.parametrize(("x", "y"), [("0.5", 1), ("1.49", 1), ("2.5", 3), ("164222.46", 164222)])
def test_round_half_up(x, y):
    assert round_half_up(Decimal(x)) == y


def test_indicative_premium_follows_quote_rounding_steps():
    silver = SEED_PRODUCTS[0]["plans"][0]
    assert indicative_premium(silver) == 415_185  # 351,852 + 63,333


def test_starting_premium_picks_cheapest_and_handles_edge_cases():
    silver, gold = SEED_PRODUCTS[0]["plans"]
    assert starting_premium([gold, silver]) == indicative_premium(silver)
    assert starting_premium([]) is None
    assert indicative_premium({**silver, "sumInsuredOptions": [1]}) is None


def test_iso_matches_original_timestamp_format():
    from datetime import UTC, datetime

    assert iso(datetime(2026, 6, 15, 10, 0, 0, 123456, tzinfo=UTC)) == "2026-06-15T10:00:00.123Z"
    assert iso("2026-06-15T10:00:00+00:00") == "2026-06-15T10:00:00.000Z"


def test_settings(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings()
    with pytest.raises(ValidationError):
        Settings(database_url="x", default_tax_rate=2)
    s = Settings(database_url="x")
    assert (s.port, s.default_tax_rate, s.seed_on_start) == (3002, 0.18, False)
