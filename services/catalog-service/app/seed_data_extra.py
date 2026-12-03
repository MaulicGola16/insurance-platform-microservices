"""More demo products (fictitious, Nexora-branded) so every category has several options to compare and filter.

Same structure and money conventions as seed_data.py: paise; ₹1 lakh = 1,00,00,000 paise. Fixed UUIDs (c3…).
"""

from typing import Any

L = 10_000_000  # ₹1 lakh in paise
CR = 100 * L
_K = 100_000  # ₹1,000 in paise

EXTRA_IDS = {
    "healthFamily": "a1c0ffee-0004-4000-8000-000000000004",
    "healthSenior": "a1c0ffee-0005-4000-8000-000000000005",
    "healthTopUp": "a1c0ffee-0006-4000-8000-000000000006",
    "healthCritical": "a1c0ffee-0007-4000-8000-000000000007",
    "motorTwoWheeler": "a1c0ffee-0008-4000-8000-000000000008",
    "motorEv": "a1c0ffee-0009-4000-8000-000000000009",
    "motorCommercial": "a1c0ffee-0010-4000-8000-000000000010",
    "lifeReturn": "a1c0ffee-0011-4000-8000-000000000011",
    "lifeSavings": "a1c0ffee-0012-4000-8000-000000000012",
    "lifeChild": "a1c0ffee-0013-4000-8000-000000000013",
}

_ADULT_AGE = [
    {"min": 18, "max": 35, "factor": 1.0},
    {"min": 36, "max": 45, "factor": 1.3},
    {"min": 46, "max": 60, "factor": 1.8},
    {"min": 61, "max": 65, "factor": 2.4},
]
_SENIOR_AGE = [
    {"min": 56, "max": 65, "factor": 1.0},
    {"min": 66, "max": 75, "factor": 1.4},
    {"min": 76, "max": 80, "factor": 1.9},
]
_LIFE_AGE = [
    {"min": 18, "max": 30, "factor": 1.0},
    {"min": 31, "max": 40, "factor": 1.4},
    {"min": 41, "max": 50, "factor": 2.2},
    {"min": 51, "max": 60, "factor": 3.5},
]
_PARENT_AGE = [{"min": 21, "max": 35, "factor": 1.0}, {"min": 36, "max": 50, "factor": 1.5}]
_VEH_AGE = [
    {"min": 0, "max": 2, "factor": 1.0},
    {"min": 3, "max": 5, "factor": 1.15},
    {"min": 6, "max": 10, "factor": 1.35},
    {"min": 11, "max": 15, "factor": 1.6},
]


def _rule(
    base: int, basis: str, risk: list[dict[str, Any]], si: list[tuple[int, int, float]]
) -> dict[str, Any]:
    return {
        "baseRatePerLakh": base,
        "riskFactorBasis": basis,
        "riskBands": risk,
        "sumInsuredBands": [{"minPaise": lo, "maxPaise": hi, "factor": f} for lo, hi, f in si],
        "taxRate": 0.18,
    }


def _plan(
    plan_id: str,
    name: str,
    description: str,
    coverage: list[dict[str, Any]],
    exclusions: list[str],
    si: list[int],
    terms: list[int],
    add_ons: list[dict[str, Any]],
    rule: dict[str, Any],
) -> dict[str, Any]:
    return {
        "planId": plan_id,
        "name": name,
        "description": description,
        "coverage": coverage,
        "exclusions": exclusions,
        "sumInsuredOptions": si,
        "termOptionsMonths": terms,
        "addOns": add_ons,
        "premiumRule": rule,
    }


def _id(n: int) -> str:
    return f"c3c0ffee-{n:04d}-4000-8000-{n:012d}"


ROOM = {"code": "ROOM_RENT_WAIVER", "name": "Room rent waiver", "pricePaise": 150_000}
RESTORE = {"code": "RESTORE_BENEFIT", "name": "Restore sum insured once a year", "pricePaise": 250_000}
OPD = {"code": "OPD_COVER", "name": "OPD consultations", "pricePaise": 200_000}
ZERO_DEP = {"code": "ZERO_DEP", "name": "Zero depreciation", "pricePaise": 300_000}
ROADSIDE = {"code": "ROADSIDE_ASSIST", "name": "Roadside assistance", "pricePaise": 50_000}
ENGINE = {"code": "ENGINE_PROTECT", "name": "Engine protection", "pricePaise": 150_000}
ADB = {"code": "ACCIDENTAL_DEATH", "name": "Accidental death benefit", "pricePaise": 300_000}
WAIVER = {"code": "PREMIUM_WAIVER", "name": "Waiver of premium on disability", "pricePaise": 200_000}

EXTRA_PRODUCTS: list[dict[str, Any]] = [
    # ------------------------------------------------------------------ HEALTH
    {
        "id": EXTRA_IDS["healthFamily"],
        "code": "HEALTH-FAMILY",
        "type": "HEALTH",
        "name": "Family Floater Care",
        "description": "One shared sum insured for you, your spouse and up to three children. Maternity and newborn "
        "cover on the higher plan.",
        "plans": [
            _plan(
                _id(1),
                "Family Essential",
                "Shared hospital cover for a family of up to five.",
                [
                    {"name": "Hospitalisation (shared)", "limit": 15 * L},
                    {"name": "Day-care procedures", "limit": 3 * L},
                    {"name": "Ambulance", "limit": 3 * _K},
                ],
                ["Cosmetic surgery", "Pre-existing diseases in the first 3 years", "Maternity"],
                [5 * L, 10 * L, 15 * L],
                [12, 24],
                [ROOM],
                _rule(165_000, "AGE", _ADULT_AGE, [(5 * L, 10 * L, 1.0), (10 * L + 1, 15 * L, 0.92)]),
            ),
            _plan(
                _id(2),
                "Family Plus",
                "Higher shared cover with maternity, newborn and annual health check-ups.",
                [
                    {"name": "Hospitalisation (shared)", "limit": 50 * L},
                    {"name": "Maternity", "limit": 1 * L},
                    {"name": "Newborn baby cover", "limit": 2 * L},
                    {"name": "Annual health check-up", "limit": 5 * _K},
                ],
                ["Cosmetic surgery", "Pre-existing diseases in the first 2 years"],
                [10 * L, 25 * L, 50 * L],
                [12, 24, 36],
                [ROOM, RESTORE, OPD],
                _rule(185_000, "AGE", _ADULT_AGE, [(10 * L, 25 * L, 1.0), (25 * L + 1, 50 * L, 0.85)]),
            ),
        ],
    },
    {
        "id": EXTRA_IDS["healthSenior"],
        "code": "HEALTH-SENIOR",
        "type": "HEALTH",
        "name": "Senior Health Shield",
        "description": "Health cover for people aged 56 to 80, with pre-existing diseases covered after one year and "
        "no pre-policy medical tests up to ₹5 lakh.",
        "plans": [
            _plan(
                _id(3),
                "Senior Classic",
                "Hospital cover with a 20% co-payment on every claim.",
                [
                    {"name": "Hospitalisation", "limit": 5 * L},
                    {"name": "Cataract (per eye)", "limit": 40 * _K},
                ],
                ["Pre-existing diseases in the first year", "20% co-payment applies"],
                [3 * L, 5 * L],
                [12],
                [ROOM],
                _rule(210_000, "AGE", _SENIOR_AGE, [(3 * L, 5 * L, 1.0)]),
            ),
            _plan(
                _id(4),
                "Senior Premier",
                "No co-payment, domiciliary treatment and home nursing.",
                [
                    {"name": "Hospitalisation", "limit": 10 * L},
                    {"name": "Domiciliary treatment", "limit": 1 * L},
                    {"name": "Home nursing (per year)", "limit": 50 * _K},
                ],
                ["Pre-existing diseases in the first year"],
                [5 * L, 10 * L],
                [12, 24],
                [ROOM, RESTORE],
                _rule(260_000, "AGE", _SENIOR_AGE, [(5 * L, 10 * L, 1.0)]),
            ),
        ],
    },
    {
        "id": EXTRA_IDS["healthTopUp"],
        "code": "HEALTH-TOPUP",
        "type": "HEALTH",
        "name": "Super Top-up",
        "description": "Pays hospital bills above a deductible in a policy year (your base policy or employer cover "
        "pays first). Large cover at a low premium.",
        "plans": [
            _plan(
                _id(5),
                "Top-up 3L deductible",
                "Covers yearly hospital bills above ₹3 lakh.",
                [{"name": "Hospitalisation above ₹3 lakh deductible", "limit": 20 * L}],
                ["Claims below the ₹3 lakh yearly deductible", "Cosmetic surgery"],
                [10 * L, 20 * L],
                [12, 24],
                [],
                _rule(45_000, "AGE", _ADULT_AGE, [(10 * L, 20 * L, 1.0)]),
            ),
            _plan(
                _id(6),
                "Top-up 5L deductible",
                "Covers yearly hospital bills above ₹5 lakh.",
                [{"name": "Hospitalisation above ₹5 lakh deductible", "limit": 50 * L}],
                ["Claims below the ₹5 lakh yearly deductible", "Cosmetic surgery"],
                [20 * L, 50 * L],
                [12, 24],
                [],
                _rule(30_000, "AGE", _ADULT_AGE, [(20 * L, 50 * L, 1.0)]),
            ),
        ],
    },
    {
        "id": EXTRA_IDS["healthCritical"],
        "code": "HEALTH-CRITICAL",
        "type": "HEALTH",
        "name": "Critical Illness Guard",
        "description": "Lump-sum payout on first diagnosis of one of 32 listed critical illnesses (cancer, heart "
        "attack, stroke, kidney failure…), whatever the treatment cost.",
        "plans": [
            _plan(
                _id(7),
                "CI 32",
                "Lump sum on diagnosis of 32 critical illnesses.",
                [{"name": "Lump sum on diagnosis", "limit": 50 * L}],
                ["Illness diagnosed in the first 90 days", "Pre-existing critical illness"],
                [10 * L, 25 * L, 50 * L],
                [12, 24, 36],
                [],
                _rule(55_000, "AGE", _ADULT_AGE, [(10 * L, 25 * L, 1.0), (25 * L + 1, 50 * L, 0.9)]),
            ),
        ],
    },
    # ------------------------------------------------------------------ MOTOR
    {
        "id": EXTRA_IDS["motorTwoWheeler"],
        "code": "MOTOR-TWO-WHEELER",
        "type": "MOTOR",
        "name": "Two Wheeler Protect",
        "description": "Scooter and motorcycle insurance. Sum insured is the vehicle IDV.",
        "plans": [
            _plan(
                _id(8),
                "Two Wheeler Third Party",
                "Mandatory third-party liability with ₹15 lakh owner-driver PA.",
                [{"name": "Third-party property damage", "limit": 1 * L}],
                ["Own damage", "Riding without a valid licence"],
                [50 * _K, 1 * L, 15 * L // 10],
                [12, 36],
                [ROADSIDE],
                _rule(90_000, "VEHICLE_AGE", _VEH_AGE, [(50 * _K, 1 * L, 1.0), (1 * L + 1, 2 * L, 0.95)]),
            ),
            _plan(
                _id(9),
                "Two Wheeler Comprehensive",
                "Own damage, theft and third-party liability.",
                [
                    {"name": "Own damage and theft", "limit": 15 * L // 10},
                    {"name": "Third-party property damage", "limit": 1 * L},
                ],
                ["Racing", "Riding under the influence", "Wear and tear"],
                [50 * _K, 1 * L, 15 * L // 10],
                [12, 24, 36],
                [ZERO_DEP, ROADSIDE],
                _rule(220_000, "VEHICLE_AGE", _VEH_AGE, [(50 * _K, 1 * L, 1.0), (1 * L + 1, 2 * L, 0.95)]),
            ),
        ],
    },
    {
        "id": EXTRA_IDS["motorEv"],
        "code": "MOTOR-EV",
        "type": "MOTOR",
        "name": "EV Drive Cover",
        "description": "Comprehensive cover for electric cars, including battery, charger and charging-cable damage.",
        "plans": [
            _plan(
                _id(10),
                "EV Comprehensive",
                "Own damage, battery and charger cover plus third-party liability.",
                [
                    {"name": "Own damage", "limit": 20 * L},
                    {"name": "Battery and charger", "limit": 8 * L},
                    {"name": "Third-party property damage", "limit": 75 * L // 10},
                ],
                ["Battery wear below 70% capacity", "Racing", "Unauthorised modifications"],
                [8 * L, 12 * L, 20 * L],
                [12],
                [ZERO_DEP, ROADSIDE],
                _rule(230_000, "VEHICLE_AGE", _VEH_AGE, [(8 * L, 12 * L, 1.0), (12 * L + 1, 20 * L, 0.93)]),
            ),
        ],
    },
    {
        "id": EXTRA_IDS["motorCommercial"],
        "code": "MOTOR-COMMERCIAL",
        "type": "MOTOR",
        "name": "Commercial Vehicle Cover",
        "description": "Goods carriers and taxis used for business, with driver and cleaner personal accident cover.",
        "plans": [
            _plan(
                _id(11),
                "Goods Carrier",
                "Own damage and third-party cover for light goods vehicles.",
                [
                    {"name": "Own damage", "limit": 15 * L},
                    {"name": "Third-party property damage", "limit": 75 * L // 10},
                ],
                ["Overloading beyond permit", "Driving without a commercial licence"],
                [5 * L, 10 * L, 15 * L],
                [12],
                [ROADSIDE, ENGINE],
                _rule(320_000, "VEHICLE_AGE", _VEH_AGE, [(5 * L, 15 * L, 1.0)]),
            ),
        ],
    },
    # ------------------------------------------------------------------ LIFE
    {
        "id": EXTRA_IDS["lifeReturn"],
        "code": "LIFE-TROP",
        "type": "LIFE",
        "name": "Term with Return of Premium",
        "description": "Term life cover that returns the premiums you paid if you outlive the policy term.",
        "plans": [
            _plan(
                _id(12),
                "TROP Classic",
                "Death benefit, or premiums returned at maturity.",
                [
                    {"name": "Death benefit", "limit": 1 * CR},
                    {"name": "Return of premium at maturity", "limit": 1 * CR},
                ],
                ["Suicide in the first 12 months"],
                [25 * L, 50 * L, 1 * CR],
                [24, 36],
                [ADB, WAIVER],
                _rule(14_000, "AGE", _LIFE_AGE, [(25 * L, 50 * L, 1.0), (50 * L + 1, 1 * CR, 0.92)]),
            ),
        ],
    },
    {
        "id": EXTRA_IDS["lifeSavings"],
        "code": "LIFE-SAVINGS",
        "type": "LIFE",
        "name": "Smart Savings Plan",
        "description": "Life cover plus a guaranteed maturity amount: protection and disciplined savings in one plan.",
        "plans": [
            _plan(
                _id(13),
                "Savings 10",
                "Guaranteed maturity benefit with life cover through the term.",
                [
                    {"name": "Death benefit", "limit": 50 * L},
                    {"name": "Guaranteed maturity benefit", "limit": 25 * L},
                ],
                ["Suicide in the first 12 months", "Surrender in the first 2 years returns nothing"],
                [10 * L, 25 * L, 50 * L],
                [24, 36],
                [WAIVER],
                _rule(42_000, "AGE", _LIFE_AGE, [(10 * L, 25 * L, 1.0), (25 * L + 1, 50 * L, 0.95)]),
            ),
        ],
    },
    {
        "id": EXTRA_IDS["lifeChild"],
        "code": "LIFE-CHILD",
        "type": "LIFE",
        "name": "Child Future Plan",
        "description": "Saves for your child's education. If the parent dies, future premiums are waived and the plan "
        "continues to pay out.",
        "plans": [
            _plan(
                _id(14),
                "Education Secure",
                "Payouts at the child's key education milestones.",
                [
                    {"name": "Death benefit (parent)", "limit": 50 * L},
                    {"name": "Education milestone payouts", "limit": 25 * L},
                ],
                ["Suicide in the first 12 months"],
                [10 * L, 25 * L, 50 * L],
                [24, 36],
                [WAIVER],
                _rule(38_000, "AGE", _PARENT_AGE, [(10 * L, 50 * L, 1.0)]),
            ),
        ],
    },
]
