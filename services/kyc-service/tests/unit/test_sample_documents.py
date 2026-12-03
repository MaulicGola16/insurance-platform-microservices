"""The fictitious sample documents (scripts/generate-kyc-samples.py) must pass — or, for the negative ones, fail — the
deterministic checks they are meant to exercise. Skipped when the repo's portal folder is not present."""

import io
import json
from datetime import date
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.services.kyc_rules import Declared, document_checks, id_hash, normalise_id

SAMPLES = Path(__file__).resolve().parents[4] / "frontend" / "customer-portal" / "public" / "kyc-samples"
pytestmark = pytest.mark.skipif(not (SAMPLES / "manifest.json").exists(), reason="sample documents not generated")
MANIFEST = json.loads((SAMPLES / "manifest.json").read_text(encoding="utf-8")) if (SAMPLES / "manifest.json").exists() else {}


def text_of(name: str) -> str:
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO((SAMPLES / name).read_bytes())).pages)


def declared(persona: dict, id_type: str) -> Declared:
    number = persona["ids"][id_type]
    return Declared(persona["persona"], date.fromisoformat(persona["dateOfBirth"]), id_type,
                    id_hash("p", id_type, number), normalise_id(number)[-4:], persona["annualIncomeRupees"] * 100)


@pytest.mark.parametrize("persona", MANIFEST.get("personas", []), ids=lambda p: p["persona"])
@pytest.mark.parametrize("id_type", ["PAN", "AADHAAR", "PASSPORT", "DRIVING_LICENCE", "VOTER_ID"])
def test_every_id_document_passes(persona: dict, id_type: str) -> None:
    checks = document_checks("ID_PROOF", declared(persona, id_type), text_of(persona["files"][id_type]), "p")
    assert {c["code"]: c["passed"] for c in checks} == {
        "KEYWORDS": True, "NO_SPECIMEN_MARKERS": True, "ID_NUMBER_MATCH": True, "DOB_MATCH": True, "NAME_MATCH": True,
    }


@pytest.mark.parametrize("persona", MANIFEST.get("personas", []), ids=lambda p: p["persona"])
@pytest.mark.parametrize(("doc_type", "key"), [("INCOME_PROOF", "INCOME_PROOF"), ("ADDRESS_PROOF", "ADDRESS_PROOF")])
def test_income_and_address_proof_pass(persona: dict, doc_type: str, key: str) -> None:
    checks = document_checks(doc_type, declared(persona, "PAN"), text_of(persona["files"][key]), "p")
    assert all(c["passed"] for c in checks), checks


def test_negative_samples_fail_their_check() -> None:
    ravi = MANIFEST["personas"][0]
    by = {
        name: {c["code"]: c["passed"] for c in document_checks("ID_PROOF", declared(ravi, "PAN"), text_of(name), "p")}
        for name in ("negative-pan-wrong-number.pdf", "negative-pan-specimen.pdf")
    }
    assert by["negative-pan-wrong-number.pdf"]["ID_NUMBER_MATCH"] is False
    assert by["negative-pan-specimen.pdf"]["NO_SPECIMEN_MARKERS"] is False
    from app.services.ai_guardrails import scan_untrusted

    assert scan_untrusted(text_of("negative-injection.pdf"))
