from datetime import date

import pytest

from app.services.kyc_rules import (
    Declared,
    EligibilityRules,
    KycFacts,
    age_on,
    dates_in,
    declared_problems,
    document_checks,
    eligibility,
    id_hash,
    id_number_problem,
    id_numbers_in,
    income_in,
    keyword_matches,
    name_match,
    pan_name_hint,
    verhoeff_ok,
)
from tests.conftest import AADHAAR_NO, PAN_NO

TODAY = date(2026, 12, 3)
RULES = EligibilityRules(10_000_000, 50_000_000, 10, 20)


@pytest.mark.parametrize(("id_type", "number", "ok"), [
    ("PAN", PAN_NO, True),
    ("PAN", "abcpr 1234 f", True),  # spaces and case are normalised
    ("PAN", "ABCXR1234F", False),  # 4th character must be a holder type
    ("PAN", "ABCPR12345", False),
    ("AADHAAR", AADHAAR_NO, True),
    ("AADHAAR", AADHAAR_NO[:-1] + str((int(AADHAAR_NO[-1]) + 1) % 10), False),  # bad Verhoeff digit
    ("AADHAAR", "123456789012", False),  # cannot start with 0/1
    ("PASSPORT", "K1234567", True),
    ("PASSPORT", "Q1234567", False),
    ("DRIVING_LICENCE", "MH12 20110012345", True),
    ("DRIVING_LICENCE", "MH1220110012", False),
    ("VOTER_ID", "ABC1234567", True),
    ("VOTER_ID", "AB12345678", False),
    ("UNKNOWN", "X", False),
])
def test_id_patterns(id_type: str, number: str, ok: bool) -> None:
    assert (id_number_problem(id_type, number) is None) is ok


def test_verhoeff() -> None:
    assert verhoeff_ok(AADHAAR_NO)
    assert not verhoeff_ok("234567890121" if AADHAAR_NO != "234567890121" else "234567890122")


def test_declared_problems() -> None:
    assert declared_problems("Asha Rao", date(1990, 3, 14), "PAN", PAN_NO, TODAY) == []
    fields = {p["field"] for p in declared_problems("R2-D2", date(2015, 1, 1), "PAN", "BAD", TODAY)}
    assert fields == {"fullName", "dateOfBirth", "idNumber"}


def test_age_and_pan_hint() -> None:
    assert age_on(date(1990, 12, 4), TODAY) == 35
    assert age_on(date(1990, 12, 3), TODAY) == 36
    assert pan_name_hint("Asha Rao", PAN_NO) is True
    assert pan_name_hint("Asha Kumar", PAN_NO) is False
    assert pan_name_hint("Acme", "ABCCR1234F") is None


def test_keyword_matching() -> None:
    matched, flags, ok = keyword_matches("PAN", "INCOME TAX DEPARTMENT  GOVT. OF INDIA  Permanent Account Number Card")
    assert ok and "income tax department" in matched and not flags
    _m, flags, ok = keyword_matches("PAN", "SPECIMEN - Permanent account number")
    assert not ok and flags == ["specimen"]
    assert keyword_matches("AADHAAR", "Unique Identification Authority of India  Aadhaar")[2]
    assert not keyword_matches("INCOME_PROOF", "holiday photo")[2]
    assert keyword_matches("INCOME_PROOF", "FORM NO. 16  Gross Total Income 12,00,000")[2]
    # whole words only: "pancake" is not "pan"
    assert keyword_matches("PAN", "pancake recipe")[0] == []


def test_patterns_in_text() -> None:
    assert dates_in("DOB: 14/03/1990 issued 2020-01-05 and 5 Jan 2021") == {
        date(1990, 3, 14), date(2020, 1, 5), date(2021, 1, 5)}
    assert id_numbers_in("PAN", f"Number {PAN_NO[:5]} {PAN_NO[5:9]} {PAN_NO[9]}") == {PAN_NO}
    spaced = f"{AADHAAR_NO[:4]} {AADHAAR_NO[4:8]} {AADHAAR_NO[8:]}"
    assert id_numbers_in("AADHAAR", f"Aadhaar {spaced}") == {AADHAAR_NO}
    assert name_match("Asha Rao", "Name: ASHA RAO") == 1.0
    assert name_match("Asha Rao", "Name: Asha Kumar") == 0.5
    assert income_in("Gross Total Income  Rs. 12,00,000 for AY 2026-27") == 120_000_000
    assert income_in("Gross Salary Rs. 12,40,000 Gross Total Income Rs. 12,00,000") == 120_000_000
    assert income_in("no figures") is None


def _declared(**over: object) -> Declared:
    base = {"full_name": "Asha Rao", "date_of_birth": date(1990, 3, 14), "id_type": "PAN",
                "id_hash": id_hash("p", "PAN", PAN_NO), "id_last4": PAN_NO[-4:], "annual_income": 120_000_000}
    base.update(over)
    return Declared(**base)  # type: ignore[arg-type]


def _by_code(checks: list[dict]) -> dict[str, dict]:
    return {c["code"]: c for c in checks}


def test_document_checks_pass_for_matching_pan() -> None:
    text = f"INCOME TAX DEPARTMENT GOVT. OF INDIA Permanent Account Number {PAN_NO} ASHA RAO 14/03/1990"
    checks = _by_code(document_checks("ID_PROOF", _declared(), text, "p"))
    assert all(c["passed"] for c in checks.values()), checks


def test_document_checks_catch_mismatches() -> None:
    text = "INCOME TAX DEPARTMENT Permanent Account Number ZZZPZ9999Z RAVI KUMAR 01/01/1980 SPECIMEN"
    checks = _by_code(document_checks("ID_PROOF", _declared(), text, "p"))
    assert checks["ID_NUMBER_MATCH"]["passed"] is False and checks["ID_NUMBER_MATCH"]["hard"]
    assert checks["DOB_MATCH"]["passed"] is False
    assert checks["NAME_MATCH"]["passed"] is False
    assert checks["NO_SPECIMEN_MARKERS"]["passed"] is False


def test_document_checks_use_validated_model_fields() -> None:
    # image: no text layer; the model's read-out is validated with the same patterns
    extracted = {"idNumber": PAN_NO, "dateOfBirth": "1990-03-14", "nameOnDocument": "Asha Rao"}
    checks = _by_code(document_checks("ID_PROOF", _declared(), "Income Tax Department Permanent Account Number",
                                      "p", extracted))
    assert checks["ID_NUMBER_MATCH"]["passed"] and checks["DOB_MATCH"]["passed"]
    bad = _by_code(document_checks("ID_PROOF", _declared(), "", "p", {"idNumber": "not-a-pan"}))
    assert bad["MODEL_ID_FORMAT"]["passed"] is False
    assert bad["ID_NUMBER_MATCH"]["passed"] is None  # nothing usable: unknown, not a pass


def test_income_check() -> None:
    ok = _by_code(document_checks("INCOME_PROOF", _declared(), "Form 16 Asha Rao Gross Total Income Rs 11,50,000", "p"))
    assert ok["INCOME_MATCH"]["passed"] is True
    far = _by_code(document_checks("INCOME_PROOF", _declared(), "Form 16 Asha Rao Gross Total Income Rs 5,00,000", "p"))
    assert far["INCOME_MATCH"]["passed"] is False


VERIFIED = KycFacts("VERIFIED", date(1990, 3, 14), 120_000_000, True)


@pytest.mark.parametrize(("facts", "product", "si", "age", "eligible", "codes"), [
    (KycFacts("NOT_STARTED", None, None, False), "HEALTH", 10_000_000, None, True, []),  # ₹1L: basic
    (KycFacts("NOT_STARTED", None, None, False), "HEALTH", 50_000_000, 30, False, ["KYC_REQUIRED"]),  # ₹5L
    (KycFacts("AWAITING_REVIEW", None, None, False), "MOTOR", 20_000_000, None, False, ["KYC_REQUIRED"]),
    (VERIFIED, "HEALTH", 50_000_000, 36, True, []),
    (VERIFIED, "HEALTH", 50_000_000, 30, False, ["AGE_MISMATCH"]),
    (KycFacts("VERIFIED", date(1990, 3, 14), 120_000_000, False), "LIFE", 100_000_000, 36, False,
     ["INCOME_PROOF_REQUIRED"]),
    (VERIFIED, "HEALTH", 100_000_000, 36, True, []),  # ₹10L ≤ 10 × ₹12L
    (KycFacts("VERIFIED", date(1990, 3, 14), 5_000_000, True), "HEALTH", 100_000_000, 36, False,
     ["EXCEEDS_INCOME_MULTIPLE"]),  # ₹10L > 10 × ₹50k
    (KycFacts("VERIFIED", date(1990, 3, 14), None, False), "MOTOR", 100_000_000, None, True, []),  # no income cap
])
def test_eligibility(facts: KycFacts, product: str, si: int, age: int | None, eligible: bool, codes: list[str]) -> None:
    result = eligibility(RULES, facts, product, si, age, TODAY)
    assert result["eligible"] is eligible
    assert [r["code"] for r in result["reasons"]] == codes


def test_max_sum_insured() -> None:
    assert eligibility(RULES, KycFacts("NOT_STARTED", None, None, False), "HEALTH", 1, None, TODAY)[
        "maxSumInsured"] == 10_000_000
    assert eligibility(RULES, VERIFIED, "HEALTH", 1, None, TODAY)["maxSumInsured"] == 1_200_000_000
    assert eligibility(RULES, VERIFIED, "LIFE", 1, None, TODAY)["maxSumInsured"] == 2_400_000_000
    assert eligibility(RULES, VERIFIED, "MOTOR", 1, None, TODAY)["maxSumInsured"] is None


def test_rupee_format_uses_indian_grouping() -> None:
    from app.services.kyc_rules import _rs

    assert [_rs(p) for p in (50_000, 10_000_000, 50_000_000, 1_200_000_000)] == [
        "₹500", "₹1,00,000", "₹5,00,000", "₹1,20,00,000"]
