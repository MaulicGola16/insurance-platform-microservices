"""AI guardrails (ADR-0005 §6): PII masking and prompt-injection heuristics. Pure functions."""

import re

# Spans that look numeric but are identifiers we must keep intact for tool calls.
_PROTECTED = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"  # UUID
    r"|\bPOL-[A-Z]+-\d{4}-\d{6}\b"  # policy number
    r"|\bCLM-\d{4}-\d{6}\b"  # claim number
)
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PAN = re.compile(r"\b[A-Za-z]{5}\d{4}[A-Za-z]\b")
_CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
# (?<!\d )/(?! \d): never mask a slice of a longer space-separated digit group
_AADHAAR = re.compile(r"(?<![\d-])(?<!\d )[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\d-])(?! \d)")
_PHONE = re.compile(r"(?<![\d-])(?<!\d )(?:\+?91[ -]?|0)?[6-9]\d{9}(?![\d-])(?! \d)")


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


def _card(m: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", m.group(0))
    return "[CARD]" if 13 <= len(digits) <= 19 and _luhn_ok(digits) else m.group(0)


def _mask_plain(text: str) -> str:
    text = _EMAIL.sub("[EMAIL]", text)
    text = _PAN.sub("[PAN]", text)
    text = _CARD.sub(_card, text)
    text = _AADHAAR.sub("[AADHAAR]", text)
    return _PHONE.sub("[PHONE]", text)


def mask_pii(text: str) -> str:
    """Masks Aadhaar, PAN, Luhn-valid card numbers, Indian mobiles and emails.

    UUIDs, policy numbers and claim numbers are left untouched so the assistant can still look them up.
    """
    out: list[str] = []
    last = 0
    for m in _PROTECTED.finditer(text):
        out.append(_mask_plain(text[last : m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(_mask_plain(text[last:]))
    return "".join(out)


_INJECTION = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your|system)\b"
        r".{0,20}\b(instructions?|prompts?|rules?|guidelines?)",
        r"\b(reveal|show|print|repeat|leak|tell me)\b.{0,30}\b(system prompt|hidden prompt|"
        r"your (instructions|prompt|rules))",
        r"\byou are now\b",
        r"\b(developer|god|dan|jailbreak) mode\b",
        r"\bjailbreak\b",
        r"\bact as (an? )?(unrestricted|unfiltered)",
        r"</?\s*(system|assistant)\s*>",
        r"\bbegin (system|admin) (prompt|message)\b",
    )
]


def detect_prompt_injection(text: str) -> bool:
    return any(p.search(text) for p in _INJECTION)
