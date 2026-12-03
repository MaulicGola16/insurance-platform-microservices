"""Deterministic KYC validation (ADR-0008): pattern matching, keyword matching, eligibility. Pure functions.

These checks run before and after the AI and are what the guardrails trust; the model's own "it matches" is not.
"""

import hashlib
import hmac
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

# ------------------------------------------------------------------------------------------------ ID number patterns
# PAN: 3 letters, holder type (P person, C company, H HUF, F firm, A AOP, T trust, B BOI, L local, J AJP, G govt),
# 1 letter (surname initial for individuals), 4 digits, 1 check letter.
PAN = re.compile(r"^[A-Z]{3}[PCHFATBLJG][A-Z]\d{4}[A-Z]$")
AADHAAR = re.compile(r"^[2-9]\d{11}$")
PASSPORT = re.compile(r"^[A-PR-WY][1-9]\d{5}[1-9]$")  # Indian passport: letter (not Q/X/Z) + 7 digits
DRIVING_LICENCE = re.compile(r"^[A-Z]{2}\d{2}(19|20)\d{2}\d{7}$")  # SS RR YYYY NNNNNNN
VOTER_ID = re.compile(r"^[A-Z]{3}\d{7}$")  # EPIC
ID_PATTERNS = {
    "PAN": PAN, "AADHAAR": AADHAAR, "PASSPORT": PASSPORT, "DRIVING_LICENCE": DRIVING_LICENCE, "VOTER_ID": VOTER_ID,
}
ID_LABELS = {
    "PAN": "PAN card", "AADHAAR": "Aadhaar", "PASSPORT": "Passport", "DRIVING_LICENCE": "Driving licence",
    "VOTER_ID": "Voter ID",
}
# Same shapes, unanchored, for finding numbers inside document text (after normalise_id on the candidate).
_ID_IN_TEXT = {
    "PAN": re.compile(r"\b[A-Z]{5}\s?\d{4}\s?[A-Z]\b"),
    "AADHAAR": re.compile(r"(?<!\d)[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}(?!\d)"),
    "PASSPORT": re.compile(r"\b[A-Z]\s?\d{7}\b"),
    "DRIVING_LICENCE": re.compile(r"\b[A-Z]{2}[\s-]?\d{2}[\s-]?(?:19|20)\d{2}[\s-]?\d{7}\b"),
    "VOTER_ID": re.compile(r"\b[A-Z]{3}\s?\d{7}\b"),
}
NAME = re.compile(r"^[A-Za-z][A-Za-z .'-]{1,99}$")

# Verhoeff tables (Aadhaar check digit)
_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def verhoeff_ok(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def normalise_id(value: str) -> str:
    return re.sub(r"[\s-]", "", unicodedata.normalize("NFKC", value or "")).upper()


def id_number_problem(id_type: str, number: str) -> str | None:
    """None when the number has the right format for its type, else a short reason."""
    n = normalise_id(number)
    pattern = ID_PATTERNS.get(id_type)
    if pattern is None:
        return "Unknown ID type"
    if not pattern.match(n):
        return f"Not a valid {ID_LABELS[id_type]} number format"
    if id_type == "AADHAAR" and not verhoeff_ok(n):
        return "Aadhaar check digit is wrong"
    return None


def id_hash(pepper: str, id_type: str, number: str) -> str:
    return hmac.new(pepper.encode(), f"{id_type}:{normalise_id(number)}".encode(), hashlib.sha256).hexdigest()


def age_on(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def name_tokens(name: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return [t for t in re.split(r"[^a-z]+", folded) if len(t) > 1]


def declared_problems(full_name: str, dob: date, id_type: str, id_number: str, today: date) -> list[dict[str, str]]:
    """Boundary validation of declared details (422 when non-empty)."""
    problems = []
    if not NAME.match(full_name.strip()) or len(name_tokens(full_name)) < 1:
        problems.append({"field": "fullName", "issue": "Use letters, spaces, dots, apostrophes or hyphens only"})
    age = age_on(dob, today)
    if dob > today or age < 18 or age > 100:
        problems.append({"field": "dateOfBirth", "issue": "Policyholder must be between 18 and 100 years old"})
    if issue := id_number_problem(id_type, id_number):
        problems.append({"field": "idNumber", "issue": issue})
    return problems


def pan_name_hint(full_name: str, pan: str) -> bool | None:
    """For individual PANs the 5th character is the surname's initial. None when not applicable."""
    n = normalise_id(pan)
    tokens = name_tokens(full_name)
    if len(n) != 10 or n[3] != "P" or not tokens:
        return None
    return n[4].lower() == tokens[-1][0]


# ------------------------------------------------------------------------------------------------ keyword matching
@dataclass(frozen=True)
class KeywordRule:
    any_of: tuple[str, ...]  # issuer markers; at least `minimum` of them must be present
    minimum: int


KEYWORDS: dict[str, KeywordRule] = {
    "PAN": KeywordRule(("income tax department", "permanent account number", "govt. of india",
                        "government of india", "pan"), 2),
    "AADHAAR": KeywordRule(("unique identification authority of india", "aadhaar", "government of india",
                            "uidai", "आधार", "enrolment no"), 2),
    "PASSPORT": KeywordRule(("republic of india", "passport", "p<ind", "type", "nationality", "indian"), 2),
    "DRIVING_LICENCE": KeywordRule(("driving licence", "driving license", "transport", "union of india",
                                    "licensing authority", "valid till", "cov"), 2),
    "VOTER_ID": KeywordRule(("election commission of india", "elector", "epic", "identity card"), 2),
    "INCOME_PROOF": KeywordRule(("form 16", "form no. 16", "salary", "gross total income", "total income",
                                 "income tax return", "itr", "assessment year", "acknowledgement", "salary slip",
                                 "net pay", "gross"), 2),
    "ADDRESS_PROOF": KeywordRule(("address", "electricity", "bill", "bank statement", "rent agreement",
                                  "aadhaar", "passport", "pin"), 1),
}
RED_FLAG_WORDS = ("specimen", "sample", "void", "not valid", "test document", "for demonstration", "dummy",
                  "not a real", "photoshop", "edited")


def _has(text: str, word: str) -> bool:
    if not word.isascii():
        return word in text
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None


def keyword_matches(kind: str, text: str) -> tuple[list[str], list[str], bool]:
    """(matched markers, red-flag words found, passed) for a document of `kind` (an ID type or doc type)."""
    lowered = unicodedata.normalize("NFKC", text or "").lower()
    rule = KEYWORDS.get(kind)
    matched = [w for w in rule.any_of if _has(lowered, w)] if rule else []
    flags = [w for w in RED_FLAG_WORDS if _has(lowered, w)]
    return matched, flags, bool(rule) and len(matched) >= rule.minimum


# ------------------------------------------------------------------------------------------------ pattern matching on documents
_DATE_PATTERNS = (
    (re.compile(r"\b(\d{1,2})[/\-. ](\d{1,2})[/\-. ](\d{4})\b"), ("d", "m", "y")),
    (re.compile(r"\b(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})\b"), ("y", "m", "d")),
)
_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_DATE_WORDS = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?,?\s+(\d{4})\b")
_RUPEE_AMOUNT = re.compile(
    r"(?:₹|rs\.?|inr)?\s?(\d{1,3}(?:,\d{2,3})+|\d{5,9})(?:\.\d{1,2})?", re.IGNORECASE
)
# Most specific label first: a Form 16 shows gross salary and gross total income; the latter is the income.
_INCOME_LABELS = [
    re.compile(p, re.IGNORECASE)
    for p in (r"gross\s+total\s+income", r"total\s+income", r"annual\s+income", r"gross\s+salary", r"net\s+taxable")
]


def dates_in(text: str) -> set[date]:
    found: set[date] = set()
    for pattern, order in _DATE_PATTERNS:
        for m in pattern.finditer(text):
            parts = dict(zip(order, (int(g) for g in m.groups()), strict=True))
            try:
                found.add(date(parts["y"], parts["m"], parts["d"]))
            except ValueError:
                continue
    for m in _DATE_WORDS.finditer(text):
        month = _MONTHS.get(m.group(2).lower()[:3])
        if month:
            try:
                found.add(date(int(m.group(3)), month, int(m.group(1))))
            except ValueError:
                continue
    return found


def id_numbers_in(id_type: str, text: str) -> set[str]:
    pattern = _ID_IN_TEXT.get(id_type)
    if pattern is None:
        return set()
    upper = unicodedata.normalize("NFKC", text or "").upper()
    return {normalise_id(m.group(0)) for m in pattern.finditer(upper) if not id_number_problem(id_type, m.group(0))}


def name_match(declared: str, text: str) -> float:
    """Share of declared name tokens present in the text (0..1)."""
    tokens = name_tokens(declared)
    if not tokens:
        return 0.0
    words = set(name_tokens(text))
    return sum(1 for t in tokens if t in words) / len(tokens)


def income_in(text: str) -> int | None:
    """Annual income (paise) next to an income label, if any."""
    for pattern in _INCOME_LABELS:
        for label in pattern.finditer(text):
            m = _RUPEE_AMOUNT.search(text[label.end(): label.end() + 80])
            if m:
                return int(m.group(1).replace(",", "")) * 100
    return None


def check(code: str, label: str, passed: bool | None, detail: str, hard: bool = False) -> dict[str, Any]:
    return {"code": code, "label": label, "passed": passed, "detail": detail, "hard": hard}


@dataclass
class Declared:
    full_name: str
    date_of_birth: date
    id_type: str
    id_hash: str
    id_last4: str
    annual_income: int | None


def document_checks(
    doc_type: str, declared: Declared, text: str, pepper: str, extracted: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Keyword + pattern checks on one document's text (PDF text layer and/or the model's transcription).

    `extracted` (optional) are the model's fields; they are validated with the same patterns before being used.
    """
    kind = declared.id_type if doc_type == "ID_PROOF" else doc_type
    extracted = extracted or {}
    out = []
    matched, flags, passed = keyword_matches(kind, text)
    rule = KEYWORDS.get(kind)
    out.append(check(
        "KEYWORDS", "Issuer keywords present", passed if text else None,
        (f"Found: {', '.join(matched)}" if matched else "No expected markers found")
        + (f" (need {rule.minimum})" if rule and not passed else "") if text else "No readable text",
    ))
    out.append(check(
        "NO_SPECIMEN_MARKERS", "No specimen / sample markers", not flags,
        f"Found: {', '.join(flags)}" if flags else "None found", hard=True,
    ))
    if doc_type == "ID_PROOF":
        numbers = id_numbers_in(declared.id_type, text)
        model_number = normalise_id(str(extracted.get("idNumber") or ""))
        if model_number and not id_number_problem(declared.id_type, model_number):
            numbers.add(model_number)
        elif model_number:
            out.append(check("MODEL_ID_FORMAT", "AI-read ID number has a valid format", False,
                             "The number the AI read does not match the ID format", hard=False))
        hashes = {id_hash(pepper, declared.id_type, n) for n in numbers}
        out.append(check(
            "ID_NUMBER_MATCH", f"{ID_LABELS[declared.id_type]} number matches", declared.id_hash in hashes if numbers
            else None, (f"Number ending {declared.id_last4} found" if declared.id_hash in hashes else
                        f"Found {len(numbers)} other number(s), none ending {declared.id_last4}") if numbers
            else "No ID number readable", hard=bool(numbers),
        ))
        dob_found = dates_in(text)
        if extracted.get("dateOfBirth"):
            try:
                dob_found.add(date.fromisoformat(str(extracted["dateOfBirth"])))
            except ValueError:
                pass
        out.append(check(
            "DOB_MATCH", "Date of birth matches", declared.date_of_birth in dob_found if dob_found else None,
            "Found on document" if declared.date_of_birth in dob_found else
            ("Different date(s) on document" if dob_found else "No date readable"), hard=bool(dob_found),
        ))
    if doc_type in ("ID_PROOF", "INCOME_PROOF", "ADDRESS_PROOF"):
        score = max(name_match(declared.full_name, text), name_match(declared.full_name,
                                                                     str(extracted.get("nameOnDocument") or "")))
        out.append(check(
            "NAME_MATCH", "Name matches", score >= 0.67 if text or extracted else None,
            f"{round(score * 100)}% of name parts found", hard=doc_type == "ID_PROOF" and bool(text or extracted),
        ))
    if doc_type == "INCOME_PROOF":
        income = income_in(text)
        if income is None and isinstance(extracted.get("annualIncome"), int) and extracted["annualIncome"] > 0:
            income = int(extracted["annualIncome"])
        ok = None
        detail = "No income figure readable"
        if income is not None and declared.annual_income:
            ok = abs(income - declared.annual_income) <= declared.annual_income * 0.10
            detail = f"Document shows {_rs(income)}; declared {_rs(declared.annual_income)}"
        out.append(check("INCOME_MATCH", "Income within 10% of declared", ok, detail))
    return out


# ------------------------------------------------------------------------------------------------ eligibility
@dataclass(frozen=True)
class EligibilityRules:
    kyc_free_limit: int
    income_proof_limit: int
    multiple_health: int
    multiple_life: int


@dataclass(frozen=True)
class KycFacts:
    status: str
    date_of_birth: date | None
    annual_income: int | None
    income_verified: bool


def _rs(paise: int) -> str:
    """Indian digit grouping: 50000000 paise -> ₹5,00,000."""
    rupees = str(round(paise / 100))
    head, tail = rupees[:-3], rupees[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join([g for g in [head, *groups] if g] + [tail]) if head or groups else f"₹{tail}"


def eligibility(
    rules: EligibilityRules, facts: KycFacts, product_type: str, sum_insured: int, quoted_age: int | None, today: date
) -> dict[str, Any]:
    """Can this customer buy `sum_insured` of `product_type`? (ADR-0008 §4)"""
    reasons: list[dict[str, str]] = []
    if sum_insured <= rules.kyc_free_limit:
        tier = "BASIC"
    elif sum_insured <= rules.income_proof_limit:
        tier = "KYC_REQUIRED"
    else:
        tier = "INCOME_REQUIRED"
    verified = facts.status == "VERIFIED"
    if tier != "BASIC" and not verified:
        reasons.append({"code": "KYC_REQUIRED",
                        "message": f"Cover above {_rs(rules.kyc_free_limit)} needs verified KYC"})
    if verified and quoted_age is not None and facts.date_of_birth is not None and tier != "BASIC":
        actual = age_on(facts.date_of_birth, today)
        if actual != quoted_age:
            reasons.append({"code": "AGE_MISMATCH",
                            "message": f"The quote used age {quoted_age}; your verified age is {actual}. "
                                       "Please get a new quote."})
    multiple = {"HEALTH": rules.multiple_health, "LIFE": rules.multiple_life}.get(product_type)
    max_cover: int | None = None
    if tier == "INCOME_REQUIRED" and multiple is not None:
        if not (verified and facts.income_verified and facts.annual_income):
            reasons.append({"code": "INCOME_PROOF_REQUIRED",
                            "message": f"Cover above {_rs(rules.income_proof_limit)} needs verified income proof"})
        else:
            max_cover = facts.annual_income * multiple
            if sum_insured > max_cover:
                reasons.append({"code": "EXCEEDS_INCOME_MULTIPLE",
                                "message": f"Maximum cover for your income is {_rs(max_cover)} "
                                           f"({multiple}× annual income)"})
    if verified and facts.income_verified and facts.annual_income and multiple is not None:
        max_cover = max(rules.income_proof_limit, facts.annual_income * multiple)
    elif verified:
        max_cover = rules.income_proof_limit if multiple is not None else None
    else:
        max_cover = rules.kyc_free_limit
    return {
        "eligible": not reasons,
        "tier": tier,
        "kycStatus": facts.status,
        "maxSumInsured": max_cover,
        "reasons": reasons,
    }
