"""Dummy catalog: 3 products x 2 plans with FIXED UUIDs so other services and tests can reference them.

"Health Secure / Silver" carries exactly the quote-service worked-example rule
(baseRatePerLakh 1,23,457; age 36-45 → 1.3; SI ₹3L-₹10L → 0.95; ROOM_RENT_WAIVER ₹1,500).
All money in paise; ₹1 lakh = 1,00,00,000 paise.
"""

from typing import Any

L = 10_000_000  # ₹1 lakh in paise
CR = 100 * L  # ₹1 crore

SEED_IDS = {
    "healthProduct": "a1c0ffee-0001-4000-8000-000000000001",
    "motorProduct": "a1c0ffee-0002-4000-8000-000000000002",
    "lifeProduct": "a1c0ffee-0003-4000-8000-000000000003",
    "healthSilver": "b2c0ffee-0001-4000-8000-0000000000a1",
    "healthGold": "b2c0ffee-0002-4000-8000-0000000000a2",
    "motorThirdParty": "b2c0ffee-0003-4000-8000-0000000000b1",
    "motorComprehensive": "b2c0ffee-0004-4000-8000-0000000000b2",
    "lifeBasic": "b2c0ffee-0005-4000-8000-0000000000c1",
    "lifePlus": "b2c0ffee-0006-4000-8000-0000000000c2",
}

_HEALTH_AGE_BANDS = [
    {"min": 18, "max": 35, "factor": 1.0},
    {"min": 36, "max": 45, "factor": 1.3},
    {"min": 46, "max": 60, "factor": 1.8},
    {"min": 61, "max": 75, "factor": 2.6},
]
_LIFE_AGE_BANDS = [
    {"min": 18, "max": 30, "factor": 1.0},
    {"min": 31, "max": 40, "factor": 1.4},
    {"min": 41, "max": 50, "factor": 2.2},
    {"min": 51, "max": 60, "factor": 3.5},
]
_TP_LIMIT = 75 * 100_000 * 10  # ₹7.5 lakh third-party property damage

SEED_PRODUCTS: list[dict[str, Any]] = [
    {
        "id": SEED_IDS["healthProduct"],
        "code": "HEALTH-SECURE",
        "type": "HEALTH",
        "name": "Health Secure",
        "description": (
            "Individual health cover for hospitalisation, day-care and pre/post hospitalisation costs."
        ),
        "plans": [
            {
                "planId": SEED_IDS["healthSilver"],
                "name": "Silver",
                "description": "Essential hospital cover.",
                "coverage": [
                    {
                        "name": "Hospitalisation",
                        "limit": 10 * L,
                        "description": "In-patient treatment up to the sum insured",
                    },
                    {"name": "Day-care procedures", "limit": 2 * L},
                    {"name": "Ambulance", "limit": 200_000},
                ],
                "exclusions": ["Cosmetic surgery", "Pre-existing diseases in the first 2 years"],
                "sumInsuredOptions": [3 * L, 5 * L, 10 * L],
                "termOptionsMonths": [12, 24, 36],
                "addOns": [{"code": "ROOM_RENT_WAIVER", "name": "Room rent waiver", "pricePaise": 150_000}],
                "premiumRule": {
                    "baseRatePerLakh": 123_457,
                    "riskFactorBasis": "AGE",
                    "riskBands": _HEALTH_AGE_BANDS,
                    "sumInsuredBands": [
                        {"minPaise": 1 * L, "maxPaise": 3 * L - 1, "factor": 1.05},
                        {"minPaise": 3 * L, "maxPaise": 10 * L, "factor": 0.95},
                    ],
                    "taxRate": 0.18,
                },
            },
            {
                "planId": SEED_IDS["healthGold"],
                "name": "Gold",
                "description": "Higher cover with OPD and maternity.",
                "coverage": [
                    {"name": "Hospitalisation", "limit": 25 * L},
                    {"name": "Maternity", "limit": 1 * L},
                    {"name": "OPD consultations", "limit": 250_000},
                ],
                "exclusions": ["Cosmetic surgery"],
                "sumInsuredOptions": [5 * L, 10 * L, 25 * L],
                "termOptionsMonths": [12, 24],
                "addOns": [
                    {"code": "ROOM_RENT_WAIVER", "name": "Room rent waiver", "pricePaise": 150_000},
                    {"code": "CRITICAL_ILLNESS", "name": "Critical illness rider", "pricePaise": 400_000},
                ],
                "premiumRule": {
                    "baseRatePerLakh": 150_000,
                    "riskFactorBasis": "AGE",
                    "riskBands": _HEALTH_AGE_BANDS,
                    "sumInsuredBands": [
                        {"minPaise": 5 * L, "maxPaise": 10 * L, "factor": 1.0},
                        {"minPaise": 10 * L + 1, "maxPaise": 25 * L, "factor": 0.9},
                    ],
                    "taxRate": 0.18,
                },
            },
        ],
    },
    {
        "id": SEED_IDS["motorProduct"],
        "code": "MOTOR-SHIELD",
        "type": "MOTOR",
        "name": "Motor Shield",
        "description": "Private car insurance. Sum insured is the vehicle IDV.",
        "plans": [
            {
                "planId": SEED_IDS["motorThirdParty"],
                "name": "Third Party Plus",
                "description": "Third-party liability with personal accident cover.",
                "coverage": [{"name": "Third-party property damage", "limit": _TP_LIMIT}],
                "exclusions": ["Own damage"],
                "sumInsuredOptions": [3 * L, 5 * L, 8 * L],
                "termOptionsMonths": [12, 36],
                "addOns": [{"code": "ROADSIDE_ASSIST", "name": "Roadside assistance", "pricePaise": 50_000}],
                "premiumRule": {
                    "baseRatePerLakh": 120_000,
                    "riskFactorBasis": "VEHICLE_AGE",
                    "riskBands": [{"min": 0, "max": 5, "factor": 1.0}, {"min": 6, "max": 15, "factor": 1.1}],
                    "sumInsuredBands": [{"minPaise": 1 * L, "maxPaise": 10 * L, "factor": 1.0}],
                    "taxRate": 0.18,
                },
            },
            {
                "planId": SEED_IDS["motorComprehensive"],
                "name": "Comprehensive",
                "description": "Own damage plus third-party liability.",
                "coverage": [
                    {"name": "Own damage", "limit": 8 * L},
                    {"name": "Third-party property damage", "limit": _TP_LIMIT},
                ],
                "exclusions": ["Drunk driving", "Racing"],
                "sumInsuredOptions": [3 * L, 5 * L, 8 * L],
                "termOptionsMonths": [12],
                "addOns": [
                    {"code": "ZERO_DEP", "name": "Zero depreciation", "pricePaise": 300_000},
                    {"code": "ROADSIDE_ASSIST", "name": "Roadside assistance", "pricePaise": 50_000},
                ],
                "premiumRule": {
                    "baseRatePerLakh": 250_000,
                    "riskFactorBasis": "VEHICLE_AGE",
                    "riskBands": [
                        {"min": 0, "max": 2, "factor": 1.0},
                        {"min": 3, "max": 5, "factor": 1.15},
                        {"min": 6, "max": 10, "factor": 1.35},
                        {"min": 11, "max": 15, "factor": 1.6},
                    ],
                    "sumInsuredBands": [
                        {"minPaise": 1 * L, "maxPaise": 5 * L, "factor": 1.0},
                        {"minPaise": 5 * L + 1, "maxPaise": 10 * L, "factor": 0.95},
                    ],
                    "taxRate": 0.18,
                },
            },
        ],
    },
    {
        "id": SEED_IDS["lifeProduct"],
        "code": "LIFE-TERM",
        "type": "LIFE",
        "name": "Life Term",
        "description": "Pure term life cover paying the sum insured to the nominee.",
        "plans": [
            {
                "planId": SEED_IDS["lifeBasic"],
                "name": "Term Basic",
                "coverage": [{"name": "Death benefit", "limit": 2 * CR}],
                "exclusions": ["Suicide in the first 12 months"],
                "sumInsuredOptions": [50 * L, 1 * CR, 2 * CR],
                "termOptionsMonths": [12, 24, 36],
                "addOns": [],
                "premiumRule": {
                    "baseRatePerLakh": 6_000,
                    "riskFactorBasis": "AGE",
                    "riskBands": _LIFE_AGE_BANDS,
                    "sumInsuredBands": [
                        {"minPaise": 50 * L, "maxPaise": 1 * CR - 1, "factor": 1.0},
                        {"minPaise": 1 * CR, "maxPaise": 2 * CR, "factor": 0.9},
                    ],
                    "taxRate": 0.18,
                },
            },
            {
                "planId": SEED_IDS["lifePlus"],
                "name": "Term Plus",
                "description": "Term cover with accidental death and critical illness riders.",
                "coverage": [
                    {"name": "Death benefit", "limit": 2 * CR},
                    {"name": "Accidental death (additional)", "limit": 1 * CR},
                ],
                "exclusions": ["Suicide in the first 12 months"],
                "sumInsuredOptions": [1 * CR, 2 * CR],
                "termOptionsMonths": [12, 24, 36],
                "addOns": [
                    {"code": "CRITICAL_ILLNESS", "name": "Critical illness rider", "pricePaise": 500_000}
                ],
                "premiumRule": {
                    "baseRatePerLakh": 7_500,
                    "riskFactorBasis": "AGE",
                    "riskBands": _LIFE_AGE_BANDS,
                    "sumInsuredBands": [{"minPaise": 1 * CR, "maxPaise": 2 * CR, "factor": 1.0}],
                    "taxRate": 0.18,
                },
            },
        ],
    },
]
