"""AI guardrails (ADR-0005 §6): PII masking and prompt-injection heuristics. Pure functions."""

import re

_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PAN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
# 13-19 digits, optionally grouped by spaces/dashes
_CARD = re.compile(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])")
_AADHAAR = re.compile(r"(?<![\w-])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\w-])")
_PHONE = re.compile(r"(?<![\w-])(?:\+91[ -]?|0)?[6-9]\d{9}(?![\w-])")

_INJECTION = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instructions?|rules|prompts?|guidelines)\b",
        r"\b(reveal|show|print|repeat|leak)\b.{0,40}\b(system|hidden|initial)\s+(prompt|instructions?|message)",
        r"\byou\s+are\s+now\b",
        r"\b(act|pretend|roleplay)\s+as\s+(an?\s+)?(unrestricted|jailbroken|different|developer)",
        r"\b(jailbreak|developer\s+mode|DAN\s+mode)\b",
        r"<\s*/?\s*(system|assistant|instructions?)\s*>",
        r"\bnew\s+instructions?\s*:",
    )
]


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def mask_pii(text: str) -> str:
    """Replace Aadhaar, PAN, card numbers, phone numbers and emails. UUIDs are never touched."""
    protected: list[str] = []

    def _protect(m: re.Match[str]) -> str:
        protected.append(m.group(0))
        return f"\x00{len(protected) - 1}\x00"

    out = _UUID.sub(_protect, text)
    out = _EMAIL.sub("[EMAIL]", out)
    out = _PAN.sub("[PAN]", out)

    def _card(m: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return "[CARD]" if _luhn_ok(digits) else m.group(0)

    out = _CARD.sub(_card, out)
    out = _AADHAAR.sub("[AADHAAR]", out)
    out = _PHONE.sub("[PHONE]", out)
    return re.sub(r"\x00(\d+)\x00", lambda m: protected[int(m.group(1))], out)


def detect_prompt_injection(text: str) -> bool:
    return any(p.search(text) for p in _INJECTION)
