"""Claim document types and the required-document checklist per product (BR-11)."""

from collections.abc import Iterable

DOC_TYPE_LABELS: dict[str, str] = {
    "HOSPITAL_BILL": "Final hospital bill",
    "DISCHARGE_SUMMARY": "Discharge summary",
    "MEDICAL_REPORT": "Medical / investigation report",
    "PAYMENT_RECEIPT": "Payment receipt",
    "ID_PROOF": "Photo ID of the insured",
    "REPAIR_ESTIMATE": "Repair estimate or invoice",
    "DAMAGE_PHOTO": "Photo of the damage",
    "DRIVING_LICENCE": "Driving licence",
    "VEHICLE_RC": "Vehicle registration certificate (RC)",
    "POLICE_REPORT": "Police report / FIR",
    "DEATH_CERTIFICATE": "Death certificate",
    "NOMINEE_ID_PROOF": "Photo ID of the nominee",
    "OTHER": "Other supporting document",
}
DOC_TYPES = frozenset(DOC_TYPE_LABELS)

REQUIRED_BY_PRODUCT: dict[str, tuple[str, ...]] = {
    "HEALTH": ("HOSPITAL_BILL", "DISCHARGE_SUMMARY", "ID_PROOF"),
    "MOTOR": ("REPAIR_ESTIMATE", "DAMAGE_PHOTO", "DRIVING_LICENCE", "VEHICLE_RC"),
    "LIFE": ("DEATH_CERTIFICATE", "NOMINEE_ID_PROOF"),
}


def required_documents(product_type: str | None, provided_types: Iterable[str]) -> list[dict[str, object]]:
    provided = set(provided_types)
    return [
        {"docType": t, "label": DOC_TYPE_LABELS[t], "provided": t in provided}
        for t in REQUIRED_BY_PRODUCT.get(product_type or "", ())
    ]


def missing_documents(product_type: str | None, provided_types: Iterable[str]) -> list[str]:
    return [str(d["docType"]) for d in required_documents(product_type, provided_types) if not d["provided"]]
