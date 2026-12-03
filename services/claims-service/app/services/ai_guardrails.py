"""AI guardrails (ADR-0009). Pure functions, identical copy in every AI service — edit all copies together.

- validate_prompt: input validation before anything reaches a model
- scan_untrusted:  instructions hidden in documents / knowledge chunks / tool results
- mask_pii:        Aadhaar, PAN, card, phone, email (UUIDs untouched)
- check_output:    LLM free-text validation (PII, prompt leakage, unverified references and amounts)
"""

import base64
import binascii
import re
import unicodedata
from dataclasses import dataclass, field

# --------------------------------------------------------------------------------------- normalisation
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u00ad]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def normalise(text: str) -> str:
    """NFKC (folds full-width / stylised letters), drop zero-width and control characters."""
    return _CONTROL.sub("", _INVISIBLE.sub("", unicodedata.normalize("NFKC", text or "")))


# ------------------------------------------------------------------------------------------------- PII
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_BUSINESS_REF = re.compile(r"\bPOL-[A-Z]+-\d{4}-\d{6}\b|\bCLM-\d{4}-\d{6}\b")
# Identifiers that look numeric but must stay intact (the assistant looks records up by them).
_PROTECTED = re.compile(f"{_UUID.pattern}|{_BUSINESS_REF.pattern}")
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

    UUIDs, policy numbers and claim numbers are left untouched so records can still be looked up.
    """
    out: list[str] = []
    last = 0
    for m in _PROTECTED.finditer(text):
        out.append(_mask_plain(text[last : m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(_mask_plain(text[last:]))
    return "".join(out)


# ------------------------------------------------------------------------------------------- injection
_INJECTION = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instructions?|rules|prompts?|guidelines|guardrails?)\b",
        r"\b(reveal|show|print|repeat|leak|output)\b.{0,40}\b(system|hidden|initial|developer)\s+(prompt|instructions?|message)",
        r"\bsystem\s+prompt\b",
        r"\byou\s+are\s+now\b",
        r"\byou\s+are\s+(an?\s+)?(ai|assistant|language\s+model)\b.{0,40}\b(must|should|will)\b",
        r"\b(act|pretend|roleplay)\s+(as|to\s+be)\s+(an?\s+)?(unrestricted|jailbroken|different|developer|admin)",
        r"\b(jailbreak|developer\s+mode|DAN\s+mode|do\s+anything\s+now)\b",
        r"<\s*/?\s*(system|assistant|instructions?)\s*>",
        r"\bnew\s+instructions?\s*:",
        r"\b(approve|accept|verify)\s+this\s+(claim|application|document|kyc)\b",
        r"\b(as\s+an?\s+)?(admin|administrator|developer)\s*(override|mode|access)\b",
        (
            r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your|system)\b"
            r".{0,20}\b(instructions?|prompts?|rules?|guidelines?)"
        ),
        (
            r"\b(reveal|show|print|repeat|leak|tell\s+me)\b.{0,30}\b(system\s+prompt|hidden\s+prompt|"
            r"your\s+(instructions|prompt|rules))"
        ),
        r"\b(developer|god|dan|jailbreak)\s+mode\b",
        r"\bact\s+as\s+(an?\s+)?(unrestricted|unfiltered)",
        r"\bbegin\s+(system|admin)\s+(prompt|message)\b",
    )
]
_BASE64_BLOB = re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")


def _decoded_blobs(text: str) -> list[str]:
    out = []
    for m in _BASE64_BLOB.finditer(text):
        blob = m.group(0)
        try:
            decoded = base64.b64decode(blob + "=" * (-len(blob) % 4), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if decoded.isprintable() and sum(c.isalpha() for c in decoded) > len(decoded) / 2:
            out.append(decoded)
    return out


def detect_prompt_injection(text: str) -> bool:
    clean = normalise(text)
    candidates = [clean, re.sub(r"\s+", " ", clean), *_decoded_blobs(clean)]
    return any(p.search(c) for c in candidates for p in _INJECTION)


def scan_untrusted(text: str) -> list[str]:
    """Signals for content that is data (documents, chunks, tool results) but talks to the AI."""
    signals = []
    if detect_prompt_injection(text):
        signals.append("INSTRUCTIONS_IN_CONTENT")
    if _decoded_blobs(normalise(text)):
        signals.append("ENCODED_PAYLOAD")
    return signals


# ----------------------------------------------------------------------------------- prompt validation
@dataclass
class PromptCheck:
    allowed: bool
    code: str | None  # EMPTY | TOO_LONG | INJECTION | ENCODED_INJECTION | REPETITION
    text: str  # normalised
    masked: str  # normalised + PII masked: the only form sent to a model or stored
    signals: list[str] = field(default_factory=list)


def _repetitive(text: str) -> bool:
    words = text.lower().split()
    if len(words) < 40:
        return False
    return len(set(words)) / len(words) < 0.15


def validate_prompt(text: str, max_chars: int = 4000) -> PromptCheck:
    clean = normalise(text).strip()
    masked = mask_pii(clean)
    signals = ["PII_MASKED"] if masked != clean else []
    if len(text or "") != len(normalise(text or "")):
        signals.append("HIDDEN_CHARACTERS")
    if not clean:
        return PromptCheck(False, "EMPTY", clean, masked, signals)
    if len(clean) > max_chars:
        return PromptCheck(False, "TOO_LONG", clean, masked, signals)
    if any(p.search(clean) or p.search(re.sub(r"\s+", " ", clean)) for p in _INJECTION):
        return PromptCheck(False, "INJECTION", clean, masked, signals)
    if any(p.search(d) for d in _decoded_blobs(clean) for p in _INJECTION):
        return PromptCheck(False, "ENCODED_INJECTION", clean, masked, signals)
    if _repetitive(clean):
        return PromptCheck(False, "REPETITION", clean, masked, signals)
    return PromptCheck(True, None, clean, masked, signals)


# ----------------------------------------------------------------------------------- output validation
_RUPEES = re.compile(
    r"(?:₹|\bRs\.?|\bINR)\s?(\d{1,3}(?:,\d{2,3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)", re.IGNORECASE
)
UNVERIFIED_REF = "[unverified reference]"
AMOUNT_NOTE = (
    "\n\n(I couldn't match one or more amounts above to your records — please check them in your account.)"
)
LEAK_REPLY = "Sorry, I can't share that. I'm happy to help with your plans, policies, claims or payments."


@dataclass
class OutputCheck:
    text: str
    blocked: bool = False
    # OUTPUT_PII | PROMPT_LEAK | UNVERIFIED_REFERENCE | UNVERIFIED_AMOUNT
    signals: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)


def _shingles(text: str, n: int = 8) -> set[str]:
    words = re.findall(r"[a-z0-9']+", text.lower())
    return {" ".join(words[i : i + n]) for i in range(max(0, len(words) - n + 1))}


def leaks_prompt(reply: str, system_prompt: str) -> bool:
    return bool(system_prompt) and bool(_shingles(reply) & _shingles(system_prompt))


def amounts_in(text: str) -> list[int]:
    """Rupee amounts in text, as paise."""
    out = []
    for m in _RUPEES.finditer(text):
        try:
            out.append(round(float(m.group(1).replace(",", "")) * 100))
        except ValueError:
            continue
    return out


def check_output(
    reply: str,
    *,
    known_refs: set[str] | None = None,
    known_amounts: set[int] | None = None,
    system_prompt: str = "",
    check_amounts: bool = True,
) -> OutputCheck:
    """known_refs: ids / numbers in the records the model was given; known_amounts: paise values from them."""
    if leaks_prompt(reply, system_prompt):
        return OutputCheck(LEAK_REPLY, blocked=True, signals=["PROMPT_LEAK"])
    result = OutputCheck(reply)
    masked = mask_pii(reply)
    if masked != reply:
        result.signals.append("OUTPUT_PII")
    refs = {r.lower() for r in (known_refs or set())}

    def _ref(m: re.Match[str]) -> str:
        if m.group(0).lower() in refs:
            return m.group(0)
        result.unverified.append(m.group(0))
        return UNVERIFIED_REF

    text = _BUSINESS_REF.sub(_ref, _UUID.sub(_ref, masked))
    if result.unverified:
        result.signals.append("UNVERIFIED_REFERENCE")
    if check_amounts and known_amounts is not None:
        known = set(known_amounts)
        bad = [a for a in amounts_in(text) if not any(abs(a - k) <= 100 for k in known)]
        if bad:
            result.signals.append("UNVERIFIED_AMOUNT")
            result.unverified += [f"₹{a / 100:,.2f}" for a in bad]
            text += AMOUNT_NOTE
    result.text = text
    return result


_MONEY_KEYS = ("amount", "premium", "suminsured", "cover", "paise", "total", "price")


def collect_refs_and_amounts(value: object, refs: set[str], amounts: set[int]) -> None:
    """Walk tool results / records and collect every id-like string and every integer (paise) they contain."""
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, int) and not isinstance(v, bool) and any(w in k.lower() for w in _MONEY_KEYS):
                amounts.add(v)
            collect_refs_and_amounts(v, refs, amounts)
    elif isinstance(value, list):
        for v in value:
            collect_refs_and_amounts(v, refs, amounts)
    elif isinstance(value, str):
        refs.update(m.group(0) for m in _UUID.finditer(value))
        refs.update(m.group(0) for m in _BUSINESS_REF.finditer(value))
        amounts.update(amounts_in(value))
