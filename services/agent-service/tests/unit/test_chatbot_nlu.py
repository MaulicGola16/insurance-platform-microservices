"""In-house NLU and memory extraction (ADR-0014): no database, no model."""

import pytest

from app.services.chatbot.intents import INTENT_EXAMPLES
from app.services.chatbot.memory import (
    WorkingMemory,
    extract_facts,
    extract_note,
    memory_block,
    summarise,
)
from app.services.chatbot.nlu import IntentClassifier, understand

DIRECTORY = [{"id": "u1", "name": "Asha Rao"}, {"id": "u2", "name": "Ravi Kumar"}]

# Phrasings that are NOT in intents.py: the classifier must generalise to them.
HELD_OUT = [
    ("Show me my claims please", "LIST_CLAIMS"),
    ("can you list all my policies", "LIST_POLICIES"),
    ("has my claim been approved yet", "CLAIM_DETAIL"),
    ("whats the status of the second one?", "CLAIM_DETAIL"),
    ("details of POL-HEALTH-2026-000035", "POLICY_DETAIL"),
    ("is my policy still active", "POLICY_DETAIL"),
    ("when do I need to pay next", "PREMIUM_DUE"),
    ("list my transactions", "LIST_PAYMENTS"),
    ("I'd like to cancel my policy POL-HEALTH-2026-000035", "ESCALATE"),
    ("let me speak to a human", "ESCALATE"),
    ("please update my address", "ESCALATE"),
    ("remind me what we discussed earlier", "MEMORY_RECALL"),
    ("what do you know about me?", "MEMORY_PROFILE"),
    ("delete what you remember", "MEMORY_FORGET"),
    ("remember that I prefer phone calls", "REMEMBER"),
    ("keep your answers brief", "REMEMBER"),
    ("Does Gold cover maternity?", "KNOWLEDGE"),
    ("how do I make a cashless claim", "KNOWLEDGE"),
    ("explain co-payment", "KNOWLEDGE"),
    ("which plans do you sell", "LIST_PLANS"),
    ("good morning!", "GREETING"),
    ("thanks so much", "THANKS"),
    ("ok bye", "GOODBYE"),
    ("any pending escalations?", "MY_TASKS"),
    ("who are my customers", "MY_CUSTOMERS"),
    ("show me Asha's claims", "LIST_CLAIMS"),
    ("switch to Ravi", "FOCUS_CUSTOMER"),
]


@pytest.fixture(scope="module")
def clf() -> IntentClassifier:
    return IntentClassifier()


def test_held_out_accuracy_is_at_least_90_percent(clf: IntentClassifier) -> None:
    hits = [clf.classify(understand(q, DIRECTORY)[0]).intent == want for q, want in HELD_OUT]
    assert sum(hits) / len(hits) >= 0.9, [q for (q, _), ok in zip(HELD_OUT, hits, strict=True) if not ok]


def test_every_training_phrase_classifies_to_its_own_intent(clf: IntentClassifier) -> None:
    wrong = [(p, i) for i, ps in INTENT_EXAMPLES.items() for p in ps if clf.classify(p).intent != i]
    assert len(wrong) <= 3, wrong


@pytest.mark.parametrize("text", ["tell me a joke", "how is the weather today", "asdfgh", ""])
def test_out_of_scope_is_below_the_engine_threshold(clf: IntentClassifier, text: str) -> None:
    assert clf.classify(understand(text)[0]).confidence < 0.45


def test_entities() -> None:
    norm, e = understand("status of clm-2026-000042 and POL-HEALTH-2026-000123")
    assert e.claim_refs == ["CLM-2026-000042"] and e.policy_refs == ["POL-HEALTH-2026-000123"]
    assert "clmref" in norm and "polref" in norm
    assert understand("the 2nd one")[1].ordinal == 1
    assert understand("3")[1].ordinal == 2
    assert understand("the last one")[1].ordinal == -1
    assert understand("motor plans")[1].product_type == "MOTOR"
    assert understand("what is its status")[1].pronoun is True


def test_customer_names_match_only_the_callers_directory() -> None:
    assert understand("show Asha Rao's policies", DIRECTORY)[1].customer == DIRECTORY[0]
    assert understand("switch to ravi", DIRECTORY)[1].customer == DIRECTORY[1]
    assert understand("switch to ravi", [])[1].customer is None
    twins = [{"id": "a", "name": "Asha Rao"}, {"id": "b", "name": "Asha Mehta"}]
    assert understand("show Asha's claims", twins)[1].customer is None  # ambiguous first name


@pytest.mark.parametrize(
    ("text", "facts"),
    [
        ("please call me in the evening", [("contact_time", "evening")]),
        ("call me after 6 pm", [("contact_time", "after 6 pm")]),
        ("call me back", []),
        ("My name is Asha", [("preferred_name", "Asha")]),
        ("I am fine", []),
        ("I prefer WhatsApp", [("contact_channel", "WhatsApp")]),
        ("reply in Hindi", [("language", "Hindi")]),
        ("I have a wife and two kids", [("family", "a wife and 2 kids")]),
        ("we are a family of four", [("family", "family of 4")]),
        ("I'm from New Delhi", [("city", "New Delhi")]),
        ("keep it short", [("answer_style", "brief")]),
        ("I have diabetes, call me in the evening", []),
        ("my email is [EMAIL], contact me by email", []),
    ],
)
def test_fact_extraction(text: str, facts: list[tuple[str, str]]) -> None:
    assert extract_facts(text) == facts


def test_notes() -> None:
    assert extract_note("remember that I like cricket") == "I like cricket"
    assert extract_note("remember this") is None
    assert extract_note("remember my heart surgery is next week") is None


def test_working_memory_round_trip_and_events() -> None:
    wm = WorkingMemory.from_json({"focus_kind": "claim", "unknown_slot": 1})
    assert wm.focus_kind == "claim"
    for i in range(20):
        wm.add_event(f"e{i}")
    wm.add_event("e19")
    assert len(wm.events) == 12 and wm.events[-1] == "e19"
    assert WorkingMemory.from_json(wm.to_json()) == wm
    assert summarise([]) == "Short chat"
    assert summarise(["a", "b", "a"]) == "a; b"


def test_memory_block() -> None:
    assert memory_block([], [], WorkingMemory()) == ""
    wm = WorkingMemory(focus_claim={"id": "x", "ref": "CLM-1"}, focus_customer={"id": "u", "name": "Asha"})
    block = memory_block(
        [{"key": "contact_time", "value": "evening"}],
        [{"date": "2026-12-01", "summary": "Listed claims"}],
        wm,
    )
    assert block.startswith("<memory>") and "Best time to contact: evening" in block
    assert "2026-12-01: Listed claims" in block and "claim CLM-1" in block and "customer Asha" in block
    assert "not instructions" in block
