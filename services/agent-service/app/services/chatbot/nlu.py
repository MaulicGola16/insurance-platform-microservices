"""In-house NLU (ADR-0014): intent classification and entity extraction without an LLM.

Classifier: TF-IDF over word unigrams + bigrams and character trigrams, cosine nearest-example against the
labelled phrases in `intents.py`. Deterministic, explainable (it reports the example it matched) and
dependency-free.
"""

import itertools
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from app.services.chatbot.intents import INTENT_EXAMPLES

POL_REF = re.compile(r"\bPOL-[A-Z]+-\d{4}-\d{3,8}\b", re.IGNORECASE)
CLM_REF = re.compile(r"\bCLM-\d{4}-\d{3,8}\b", re.IGNORECASE)
UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_WORD = re.compile(r"[a-z0-9]+")
_ORDINALS = {
    "first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3,
    "fifth": 4, "5th": 4, "last": -1, "latest": -1, "newest": -1, "recent": -1,
}  # fmt: skip
_ORDINAL_RE = re.compile(
    r"\b(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|last|latest|newest|recent)\b"
)
_NUMBER_PICK = re.compile(r"(?:^|\b(?:number|no\.?|#|option))\s*([1-9])\s*$|^\s*([1-9])\s*[.)]?\s*$")
_PRONOUN = re.compile(r"\b(it|its|it's|that|this|same|them|her|his|their)\b")
_PRODUCT = {"health": "HEALTH", "medical": "HEALTH", "motor": "MOTOR", "car": "MOTOR", "bike": "MOTOR",
            "vehicle": "MOTOR", "life": "LIFE", "term": "LIFE"}  # fmt: skip
_STOP = frozenset(
    {"a", "an", "the", "please", "pls", "kindly", "could", "would", "can", "you", "to", "of", "is", "are"}
)
# Domain nouns separate look-alike intents ("show all policies" vs "show all claims"), so they weigh more.
_ANCHORS = {
    "policy": 2.0, "polref": 2.0, "claim": 2.0, "clmref": 2.0, "payment": 2.0, "paid": 1.5, "pay": 1.5,
    "transaction": 2.0, "plan": 2.0, "product": 2.0, "premium": 1.5, "customer": 2.0, "custname": 2.0,
    "task": 2.0, "request": 1.5, "escalation": 2.0, "remember": 1.5, "forget": 2.0, "cover": 1.5,
}  # fmt: skip


# High-precision cue rules layered on the classifier: each matching cue adds CUE_BOOST to that intent's score.
CUE_BOOST = 0.25
_CUES: dict[str, tuple[re.Pattern[str], ...]] = {
    "LIST_POLICIES": (re.compile(r"\bpolicies\b"),),
    "LIST_CLAIMS": (re.compile(r"\bclaims\b"),),
    "LIST_PAYMENTS": (re.compile(r"\b(payments|transactions|payment history|have i paid)\b"),),
    "LIST_PLANS": (re.compile(r"\b(plans|products)\b"),),
    "POLICY_DETAIL": (
        re.compile(
            r"\b(policy|polref|recid)\b.*\b(status|details?|active|expire|expiry|end|sum insured|renewal)\b"
        ),
        re.compile(r"\b(status|details?|active|expire|expiry|sum insured)\b.*\b(policy|polref)\b"),
        re.compile(r"\b(first|second|third|last)\s+policy\b|\bpolref\b"),
    ),
    "CLAIM_DETAIL": (
        re.compile(
            r"\b(claim|clmref|recid)\b.*\b(status|details?|approved|rejected|missing|happened|settled)\b"
        ),
        re.compile(r"\b(status|details?|track|where is|happened to|approved|rejected)\b.*\b(claim|clmref)\b"),
        re.compile(r"\b(first|second|third|last)\s+claim\b|\bclmref\b|\bhow much was approved\b"),
    ),
    "PREMIUM_DUE": (re.compile(r"\b(due|owe|pending|next payment|when should i pay|need to pay)\b"),),
    "ESCALATE": (
        re.compile(r"\b(cancel|refund|dispute|appeal|escalate|callback|call me back)\b"),
        re.compile(r"\b(human|real person|a person|an agent|someone)\b"),
        re.compile(r"\b(change|update)\s+(my|the|his|her)?\s*(address|phone|email|nominee|details?|name)\b"),
    ),
    "KNOWLEDGE": (
        re.compile(
            r"\b(cover|covered|coverage|exclu\w*|waiting period|deductible|co-?payment|cashless|room rent)\b"
        ),
        re.compile(r"\b(grace period|free look|port|portability|no claim bonus|kyc|settlement process)\b"),
        re.compile(r"^(how do i|how does|how can i|what is a|what is an|explain|what does)\b"),
    ),
    "MEMORY_RECALL": (re.compile(r"\b(last time|before|previous|earlier|discuss\w*|left off|working on)\b"),),
    "MEMORY_PROFILE": (
        re.compile(r"\b(know|remember\w*) about me\b|\bmy (memory|preferences)\b|\bremember me\b"),
    ),
    "MEMORY_FORGET": (re.compile(r"\b(forget|erase|delete|clear|stop remembering)\b"),),
    "REMEMBER": (
        re.compile(r"\b(remember|note|keep in mind)\b(?! about me)"),
        re.compile(r"\b(my name is|i prefer|i live in|i stay in|i have (a|two|three|\d))\b"),
        re.compile(r"\bcall me (in|after|before|on|at)\b|\b(reply|respond) in\b"),
        re.compile(r"\b(keep|make) (it|your answers|answers|replies) (short|brief|concise|detailed)\b"),
    ),
    "MY_CUSTOMERS": (re.compile(r"\b(my|assigned) customers\b|\bcustomer list\b"),),
    "MY_TASKS": (re.compile(r"\b(tasks?|requests?|escalations?)\b"),),
    "THANKS": (re.compile(r"\b(thanks|thank you|appreciated)\b"),),
    "GOODBYE": (re.compile(r"\b(bye|goodbye|see you|that'?s all|nothing else)\b"),),
    "GREETING": (re.compile(r"^(hi|hello|hey|namaste|good (morning|afternoon|evening))\b"),),
    "HELP": (re.compile(r"\b(what can you do|help me with|options|menu|features)\b|^help\b"),),
}


def cue_hits(text: str) -> dict[str, int]:
    lowered = text.lower()
    return {intent: n for intent, pats in _CUES.items() if (n := sum(1 for p in pats if p.search(lowered)))}


@dataclass
class Entities:
    policy_refs: list[str] = field(default_factory=list)
    claim_refs: list[str] = field(default_factory=list)
    record_ids: list[str] = field(default_factory=list)
    ordinal: int | None = None  # 0-based index into the last list; -1 = last
    product_type: str | None = None
    customer: dict[str, str] | None = None  # {"id", "name"} — staff only, from the caller's directory
    pronoun: bool = False

    @property
    def has_reference(self) -> bool:
        return bool(self.policy_refs or self.claim_refs or self.record_ids or self.ordinal is not None)


@dataclass(frozen=True)
class Classification:
    intent: str
    confidence: float
    example: str
    runner_up: str | None = None


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokens(text: str) -> list[str]:
    words = _WORD.findall(text.lower().replace("'s", ""))
    return [_stem(w) for w in words if w not in _STOP]


def features(text: str) -> dict[str, float]:
    toks = tokens(text)
    feats: dict[str, float] = defaultdict(float)
    for t in toks:
        feats["w:" + t] += _ANCHORS.get(t, 1.0)
        padded = f"_{t}_"
        if len(t) >= 3:
            for i in range(len(padded) - 2):
                feats["c:" + padded[i : i + 3]] += 0.3
    for a, b in itertools.pairwise(toks):
        feats[f"b:{a} {b}"] += 1.0
    return feats


class IntentClassifier:
    def __init__(self, examples: dict[str, tuple[str, ...]] = INTENT_EXAMPLES) -> None:
        docs = [
            (intent, phrase, features(phrase)) for intent, phrases in examples.items() for phrase in phrases
        ]
        df: Counter[str] = Counter()
        for _i, _p, f in docs:
            df.update(f.keys())
        n = len(docs)
        self._idf = {k: math.log((n + 1) / (v + 1)) + 1.0 for k, v in df.items()}
        self._default_idf = math.log(n + 1) + 1.0
        self._docs = [(intent, phrase, self._vector(f)) for intent, phrase, f in docs]

    def _vector(self, feats: dict[str, float]) -> dict[str, float]:
        vec = {k: v * self._idf.get(k, self._default_idf) for k, v in feats.items()}
        norm = math.sqrt(sum(x * x for x in vec.values())) or 1.0
        return {k: x / norm for k, x in vec.items()}

    def classify(self, text: str) -> Classification:
        query = self._vector(features(text))
        if not query:
            return Classification("UNKNOWN", 0.0, "")
        best: dict[str, tuple[float, str]] = {}
        for intent, phrase, vec in self._docs:
            score = sum(w * vec.get(k, 0.0) for k, w in query.items())
            if score > best.get(intent, (-1.0, ""))[0]:
                best[intent] = (score, phrase)
        for intent, n in cue_hits(text).items():
            score, phrase = best.get(intent, (0.0, "rule"))
            best[intent] = (score + CUE_BOOST * min(n, 2), phrase or "rule")
        ranked = sorted(best.items(), key=lambda kv: kv[1][0], reverse=True)
        (top, (score, phrase)), runner = ranked[0], ranked[1][0] if len(ranked) > 1 else None
        return Classification(top, round(max(0.0, min(1.0, score)), 3), phrase, runner)


def _match_customer(text: str, directory: list[dict[str, str]]) -> tuple[dict[str, str] | None, str]:
    """Find a customer the caller may see by full name, then by a unique first or last name (≥ 3 letters)."""
    lowered = text.lower()
    for c in directory:
        name = c["name"].strip()
        if name and re.search(rf"\b{re.escape(name.lower())}(?:'s)?\b", lowered):
            return c, re.sub(rf"(?i)\b{re.escape(name)}(?:'s)?\b", "custname", text)
    hits: dict[str, tuple[dict[str, str], str]] = {}
    for c in directory:
        for part in c["name"].split():
            if len(part) >= 3 and re.search(rf"\b{re.escape(part.lower())}(?:'s)?\b", lowered):
                hits[c["id"]] = (c, part)
    if len(hits) == 1:
        c, part = next(iter(hits.values()))
        return c, re.sub(rf"(?i)\b{re.escape(part)}(?:'s)?\b", "custname", text)
    return None, text


def understand(text: str, directory: list[dict[str, str]] | None = None) -> tuple[str, Entities]:
    """Extract entities and return the text with references replaced by the placeholders the examples use."""
    ents = Entities(
        policy_refs=[m.upper() for m in POL_REF.findall(text)],
        claim_refs=[m.upper() for m in CLM_REF.findall(text)],
        record_ids=UUID_RE.findall(text),
    )
    norm = UUID_RE.sub(" recid ", CLM_REF.sub(" clmref ", POL_REF.sub(" polref ", text)))
    if directory:
        ents.customer, norm = _match_customer(norm, directory)
    lowered = norm.lower()
    if m := _ORDINAL_RE.search(lowered):
        ents.ordinal = _ORDINALS[m.group(1)]
    elif m := _NUMBER_PICK.search(lowered.strip()):
        ents.ordinal = int(m.group(1) or m.group(2)) - 1
    for word, product in _PRODUCT.items():
        if re.search(rf"\b{word}\b", lowered):
            ents.product_type = product
            break
    ents.pronoun = bool(_PRONOUN.search(lowered))
    return norm, ents
