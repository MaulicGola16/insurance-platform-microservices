"""In-house dialogue engine (ADR-0014): answers routine questions from platform data without an LLM.

Flow per turn: NLU (intent + entities) → dialogue manager (slot filling, reference resolution from working
memory) → handler (read-only tool calls with the caller's token) → templated reply. Returns None when the
question needs the LLM graph: KNOWLEDGE, UNKNOWN or low confidence (BR-18).
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.core.security import Principal
from app.services.chatbot.intents import ENGINE_INTENTS, STAFF_ONLY
from app.services.chatbot.memory import FACT_LABELS, WorkingMemory, extract_note
from app.services.chatbot.nlu import Classification, Entities, IntentClassifier, understand
from app.services.llm import _rupees, _task_type
from app.services.tools import ToolRunner

TaskLister = Callable[[], Awaitable[list[dict[str, Any]]]]

LIST_TOOL = {"policy": "list_my_policies", "claim": "list_my_claims", "payment": "list_my_payments"}
GET_TOOL = {"policy": "get_policy", "claim": "get_claim"}
_KIND_WORD = {
    "policy": re.compile(r"\b(polic(y|ies)|polref)\b"),
    "claim": re.compile(r"\b(claims?|clmref)\b"),
}
_YES = re.compile(r"^\s*(yes|yeah|yep|ok|okay|sure|go ahead|please do|confirm|do it)\b", re.IGNORECASE)
_NO = re.compile(r"^\s*(no|nope|don'?t|do not|not now|never ?mind|stop)\b", re.IGNORECASE)
_ERRORS = {
    "UNAVAILABLE": "That information is temporarily unavailable — please try again shortly.",
    "NOT_ALLOWED": "I can't look that up for you here.",
    "NOT_FOUND": "I couldn't find that record for your account.",
}


@dataclass
class EngineContext:
    principal: Principal
    text: str  # masked
    wm: WorkingMemory
    facts: list[dict[str, str]]  # {"key", "value"}
    episodes: list[dict[str, str]]  # {"date", "summary"}, newest first
    learned: list[tuple[str, str]]  # facts extracted from this message (stored by the caller)
    directory: list[dict[str, str]]  # staff: customers the caller may see
    list_tasks: TaskLister
    classified: tuple[str, float] | None = None  # set by respond(): what the NLU made of the message


@dataclass
class EngineResult:
    reply: str
    intent: str
    confidence: float
    tools_used: list[str] = field(default_factory=list)
    pending: dict[str, str] | None = None  # an escalation waiting for confirmation (BR-14)
    recalled: list[dict[str, str]] = field(default_factory=list)  # MemoryItem
    note: str | None = None  # free-text note to remember
    forget_all: bool = False
    confirmed: bool = False  # the user confirmed the pending escalation: the caller creates the task
    event: str = ""  # one line for episodic memory


def _date(value: Any) -> str:
    return str(value)[:10] if value else ""


def _ref(kind: str, item: dict[str, Any]) -> str:
    key = {"policy": "policyNumber", "claim": "claimNumber"}.get(kind, "")
    return str(item.get(key) or item.get("id", ""))[:40]


def _status(item: dict[str, Any]) -> str:
    return str(item.get("status", "")).replace("_", " ").lower()


def _line(kind: str, n: int, it: dict[str, Any]) -> str:
    if kind == "policy":
        plan = f" ({it['planName']})" if it.get("planName") else ""
        due = f", premium {_rupees(it.get('premiumAmount'))}" if _rupees(it.get("premiumAmount")) else ""
        return f"{n}. {_ref(kind, it)}{plan} — {_status(it)}{due}"
    if kind == "claim":
        amt = _rupees(it.get("claimedAmount"))
        return f"{n}. {_ref(kind, it)} — {_status(it)}{f', claimed {amt}' if amt else ''}"
    if kind == "payment":
        method = f" by {str(it['method']).lower()}" if it.get("method") else ""
        return f"{n}. {_rupees(it.get('amount'))} — {_status(it)}{method}, {_date(it.get('createdAt'))}"
    if kind == "plan":
        price = _rupees(it.get("startingPremium"))
        kind = it.get("type") or it.get("productType", "")
        return f"{n}. {it.get('name', 'Plan')} ({kind})" + (f" from {price}" if price else "")
    return f"{n}. {it.get('name', '')}"


def _policy_detail(it: dict[str, Any]) -> str:
    parts = [f"Policy {_ref('policy', it)}" + (f" — {it['planName']}" if it.get("planName") else "")]
    parts.append(f"is {_status(it)}.")
    if _rupees(it.get("sumInsured")):
        parts.append(f"Sum insured {_rupees(it.get('sumInsured'))}.")
    if _rupees(it.get("premiumAmount")):
        parts.append(f"Premium {_rupees(it.get('premiumAmount'))}.")
    if it.get("startDate") or it.get("endDate"):
        parts.append(f"Cover runs {_date(it.get('startDate'))} to {_date(it.get('endDate'))}.")
    if it.get("paymentDueBy"):
        parts.append(f"Payment due by {_date(it.get('paymentDueBy'))}.")
    return " ".join(parts)


def _claim_detail(it: dict[str, Any]) -> str:
    parts = [f"Claim {_ref('claim', it)} is {_status(it)}."]
    if _rupees(it.get("claimedAmount")):
        parts.append(f"Claimed {_rupees(it.get('claimedAmount'))}.")
    if _rupees(it.get("approvedAmount")):
        parts.append(f"Approved {_rupees(it.get('approvedAmount'))}.")
    if it.get("incidentDate"):
        parts.append(f"Incident date {_date(it.get('incidentDate'))}.")
    if it.get("assessmentStatus"):
        parts.append(f"Assessment: {str(it['assessmentStatus']).replace('_', ' ').lower()}.")
    return " ".join(parts)


class ChatEngine:
    def __init__(self, runner: ToolRunner, threshold: float = 0.45) -> None:
        self.runner = runner
        self.threshold = threshold
        self.clf = IntentClassifier()

    # ------------------------------------------------------------------------------------- entry points

    def classify(self, text: str, directory: list[dict[str, str]]) -> tuple[Classification, Entities]:
        norm, ents = understand(text, directory)
        return self.clf.classify(norm), ents

    async def respond(self, ctx: EngineContext) -> EngineResult | None:
        wm = ctx.wm
        if wm.pending_action and (_YES.match(ctx.text) or _NO.match(ctx.text)):
            return await self.confirm(ctx, bool(_YES.match(ctx.text)))
        wm.pending_action = None  # a new message discards an unconfirmed escalation
        cls, ents = self.classify(ctx.text, ctx.directory)
        intent, conf = cls.intent, cls.confidence
        ctx.classified = (intent if conf >= self.threshold else "UNKNOWN", conf)

        if wm.awaiting and ents.has_reference:  # slot filling: the user answered "which one?"
            intent, conf = wm.awaiting["intent"], max(conf, self.threshold)
        elif (
            ents.ordinal is not None
            and wm.last_list
            and (conf < self.threshold or len(ctx.text.split()) <= 4)
        ):
            kind = wm.last_list["kind"]
            intent = {"policy": "POLICY_DETAIL", "claim": "CLAIM_DETAIL", "customer": "FOCUS_CUSTOMER"}[kind]
            conf = max(conf, self.threshold)
        if intent not in ENGINE_INTENTS or conf < self.threshold:
            return None
        ctx.classified = (intent, conf)
        wm.awaiting = None
        if ents.customer and ctx.principal.role != "CUSTOMER":
            wm.focus_customer = ents.customer
        result = await self._dispatch(intent, conf, ctx, ents)
        wm.last_intent = intent
        return result

    async def confirm(self, ctx: EngineContext, yes: bool) -> EngineResult:
        """Resolve the escalation held in working memory (BR-14 for engine turns)."""
        pending, ctx.wm.pending_action = ctx.wm.pending_action or {}, None
        if not yes:
            return EngineResult(
                "No problem — I haven't raised a request. Is there anything else I can help with?",
                "ESCALATE",
                1.0,
                event="Decided not to raise a request",
            )
        return EngineResult(
            "",  # the caller creates the task and fills the reply
            "ESCALATE",
            1.0,
            tools_used=["propose_support_task"],
            pending=pending,
            confirmed=True,
            event=f"Raised a {pending.get('type', 'OTHER').replace('_', ' ').lower()} request",
        )

    # ------------------------------------------------------------------------------------- dispatch

    async def _dispatch(self, intent: str, conf: float, ctx: EngineContext, ents: Entities) -> EngineResult:
        p = ctx.principal
        if intent in STAFF_ONLY and p.role == "CUSTOMER":
            return EngineResult(
                "That's something our staff use. I can help with your own policies, claims and payments.",
                intent,
                conf,
            )
        handler = getattr(self, f"_h_{intent.lower()}")
        result: EngineResult = await handler(ctx, ents)
        result.intent, result.confidence = intent, conf
        return result

    def _customer_filter(self, ctx: EngineContext) -> tuple[str | None, list[dict[str, str]]]:
        c = ctx.wm.focus_customer if ctx.principal.role != "CUSTOMER" else None
        if not c:
            return None, []
        return c["id"], [{"type": "WORKING", "detail": f"Working on customer {c['name']}"}]

    def _greeting_name(self, ctx: EngineContext) -> tuple[str, list[dict[str, str]]]:
        name = next((f["value"] for f in ctx.facts if f["key"] == "preferred_name"), "")
        if not name:
            return "", []
        return f" {name}", [{"type": "SEMANTIC", "detail": f"Preferred name: {name}"}]

    # ------------------------------------------------------------------------------------- small talk

    async def _h_greeting(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        name, recalled = self._greeting_name(ctx)
        reply = f"Hi{name}! How can I help you today?"
        if ctx.episodes:
            last = ctx.episodes[0]
            reply = (
                f"Hi{name}, good to see you again! Last time ({last['date']}) we covered: {last['summary']}. "
            )
            reply += "How can I help today?"
            recalled.append({"type": "EPISODIC", "detail": f"{last['date']}: {last['summary']}"[:200]})
        return EngineResult(reply, "", 0, recalled=recalled)

    async def _h_thanks(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        name, recalled = self._greeting_name(ctx)
        return EngineResult(f"You're welcome{name}! Anything else I can help with?", "", 0, recalled=recalled)

    async def _h_goodbye(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        name, recalled = self._greeting_name(ctx)
        return EngineResult(f"Goodbye{name}! I'll remember where we left off.", "", 0, recalled=recalled)

    async def _h_help(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        if ctx.principal.role == "CUSTOMER":
            reply = (
                "I can show your policies, claims and payments, tell you what's due, list our plans, "
                "answer questions about cover, and raise a request with our team. I also remember your "
                "preferences — ask “what do you remember about me?”."
            )
        else:
            reply = (
                "I can list your customers, focus on one (“switch to Asha”), show their policies, claims "
                "and payments, list your open requests, and raise a request for a customer. Questions about "
                "cover go to our policy documents."
            )
        return EngineResult(reply, "", 0)

    # ------------------------------------------------------------------------------------- records

    async def _list(self, ctx: EngineContext, kind: str) -> EngineResult:
        cust, recalled = self._customer_filter(ctx)
        outcome = await self.runner.records(kind, ctx.principal, cust)
        tools = [LIST_TOOL[kind]]
        if err := outcome.result.get("error"):
            return EngineResult(_ERRORS.get(err, _ERRORS["NOT_FOUND"]), "", 0, tools, recalled=recalled)
        items = outcome.result.get("items", [])
        whose = f"{ctx.wm.focus_customer['name']}'s" if cust and ctx.wm.focus_customer else "Your"
        noun = {"policy": "policies", "claim": "claims", "payment": "payments"}[kind]
        if not items:
            who = f"{ctx.wm.focus_customer['name']} has" if cust and ctx.wm.focus_customer else "You have"
            return EngineResult(
                f"{who} no {noun} on record.", "", 0, tools, recalled=recalled, event=f"Listed {noun}"
            )
        lines = [_line(kind, n, it) for n, it in enumerate(items[:10], 1)]
        if kind in ("policy", "claim"):
            ctx.wm.last_list = {
                "kind": kind,
                "items": [{"id": str(i.get("id")), "ref": _ref(kind, i)} for i in items[:10]],
            }
            hint = f"\n\nAsk about any of them, e.g. “the first one” or “status of {_ref(kind, items[0])}”."
        else:
            hint = ""
        reply = f"{whose} {noun}:\n" + "\n".join(lines) + hint
        return EngineResult(reply, "", 0, tools, recalled=recalled, event=f"Listed {whose.lower()} {noun}")

    async def _h_list_policies(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        return await self._list(ctx, "policy")

    async def _h_list_claims(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        return await self._list(ctx, "claim")

    async def _h_list_payments(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        return await self._list(ctx, "payment")

    def _kind_for(self, intent_kind: str, ctx: EngineContext, ents: Entities) -> str:
        """Which record type a detail question is about: explicit word > last list (ordinals) > last focus."""
        lowered = understand(ctx.text)[0].lower()
        explicit = [k for k, pat in _KIND_WORD.items() if pat.search(lowered)]
        if len(explicit) == 1:
            return explicit[0]
        if ents.ordinal is not None and ctx.wm.last_list and ctx.wm.last_list["kind"] in GET_TOOL:
            return str(ctx.wm.last_list["kind"])
        if ents.pronoun and ctx.wm.focus_kind:
            return ctx.wm.focus_kind
        return intent_kind

    async def _detail(self, ctx: EngineContext, ents: Entities, intent_kind: str) -> EngineResult:
        wm, p = ctx.wm, ctx.principal
        kind = self._kind_for(intent_kind, ctx, ents)
        intent = "POLICY_DETAIL" if kind == "policy" else "CLAIM_DETAIL"
        tools: list[str] = []
        recalled: list[dict[str, str]] = []
        target: str | None = None
        refs = ents.policy_refs if kind == "policy" else ents.claim_refs
        if ents.record_ids:
            target = ents.record_ids[0]
        elif refs:  # a POL-/CLM- number: find its id among the caller's records
            outcome = await self.runner.records(kind, p)
            tools.append(LIST_TOOL[kind])
            match = [i for i in outcome.result.get("items", []) if _ref(kind, i).upper() == refs[0]]
            if not match:
                return EngineResult(f"I couldn't find {refs[0]} on your account.", "", 0, tools)
            target = str(match[0].get("id"))
        elif ents.ordinal is not None and wm.last_list and wm.last_list["kind"] == kind:
            items = wm.last_list["items"]
            idx = ents.ordinal
            if not -len(items) <= idx < len(items):
                return EngineResult(f"The last list only had {len(items)} {kind} item(s) — which one?", "", 0)
            target = items[idx]["id"]
            recalled.append({"type": "WORKING", "detail": f"“{ctx.text.strip()[:60]}” → {items[idx]['ref']}"})
        elif (focus := wm.focus_policy if kind == "policy" else wm.focus_claim) is not None:
            target = focus["id"]
            recalled.append({"type": "WORKING", "detail": f"Still talking about {kind} {focus['ref']}"})
        else:  # nothing to go on: list them and ask which one (slot filling)
            cust, recalled = self._customer_filter(ctx)
            outcome = await self.runner.records(kind, p, cust)
            tools.append(LIST_TOOL[kind])
            if err := outcome.result.get("error"):
                return EngineResult(_ERRORS.get(err, _ERRORS["NOT_FOUND"]), "", 0, tools)
            items = outcome.result.get("items", [])
            if not items:
                noun = "policies" if kind == "policy" else "claims"
                return EngineResult(f"There are no {noun} on record.", "", 0, tools, recalled=recalled)
            if len(items) > 1:
                wm.last_list = {
                    "kind": kind,
                    "items": [{"id": str(i.get("id")), "ref": _ref(kind, i)} for i in items[:10]],
                }
                wm.awaiting = {"intent": intent, "kind": kind}
                lines = [_line(kind, n, it) for n, it in enumerate(items[:10], 1)]
                reply = f"Which {kind}? \n" + "\n".join(lines) + "\n\nReply with a number or the reference."
                return EngineResult(reply, "", 0, tools, recalled=recalled, event=f"Asked which {kind}")
            target = str(items[0].get("id"))

        outcome = await self.runner.record(kind, str(target), p)
        tools.append(GET_TOOL[kind])
        if err := outcome.result.get("error"):
            return EngineResult(_ERRORS.get(err, _ERRORS["NOT_FOUND"]), "", 0, tools, recalled=recalled)
        item = outcome.result
        ref = {"id": str(item.get("id", target)), "ref": _ref(kind, item)}
        if kind == "policy":
            wm.focus_policy = ref
        else:
            wm.focus_claim = ref
        wm.focus_kind = kind
        reply = _policy_detail(item) if kind == "policy" else _claim_detail(item)
        return EngineResult(reply, "", 0, tools, recalled=recalled, event=f"Checked {kind} {ref['ref']}")

    async def _h_policy_detail(self, ctx: EngineContext, ents: Entities) -> EngineResult:
        return await self._detail(ctx, ents, "policy")

    async def _h_claim_detail(self, ctx: EngineContext, ents: Entities) -> EngineResult:
        return await self._detail(ctx, ents, "claim")

    async def _h_premium_due(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        cust, recalled = self._customer_filter(ctx)
        outcome = await self.runner.records("policy", ctx.principal, cust)
        tools = [LIST_TOOL["policy"]]
        if err := outcome.result.get("error"):
            return EngineResult(_ERRORS.get(err, _ERRORS["NOT_FOUND"]), "", 0, tools)
        due = [
            i
            for i in outcome.result.get("items", [])
            if i.get("paymentDueBy")
            or str(i.get("status", "")).upper() in ("PENDING_PAYMENT", "GRACE", "LAPSED")
        ]
        if not due:
            return EngineResult(
                "Nothing is due right now — all premiums are up to date.",
                "",
                0,
                tools,
                recalled=recalled,
                event="Checked dues",
            )
        lines = [
            f"• {_ref('policy', i)}: {_rupees(i.get('premiumAmount')) or 'premium'} — {_status(i)}"
            + (f", due by {_date(i.get('paymentDueBy'))}" if i.get("paymentDueBy") else "")
            for i in due[:5]
        ]
        return EngineResult(
            "Payments due:\n" + "\n".join(lines), "", 0, tools, recalled=recalled, event="Checked dues"
        )

    async def _h_list_plans(self, ctx: EngineContext, ents: Entities) -> EngineResult:
        args = {"productType": ents.product_type} if ents.product_type else {}
        outcome = await self.runner.run("list_plans", args, ctx.principal, _no_task)
        tools = ["list_plans"]
        if err := outcome.result.get("error"):
            return EngineResult(_ERRORS.get(err, _ERRORS["NOT_FOUND"]), "", 0, tools)
        items = outcome.result.get("items", [])
        if not items:
            return EngineResult("No plans are available right now.", "", 0, tools)
        lines = [_line("plan", n, it) for n, it in enumerate(items[:8], 1)]
        kind = f"{ents.product_type.lower()} " if ents.product_type else ""
        return EngineResult(
            f"Our {kind}plans:\n" + "\n".join(lines), "", 0, tools, event=f"Browsed {kind}plans"
        )

    # ------------------------------------------------------------------------------------- escalation

    async def _h_escalate(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        wm = ctx.wm
        task_type = _task_type(ctx.text.lower())
        about: list[str] = []
        if wm.focus_policy and task_type in ("CANCEL_POLICY", "REFUND_REQUEST"):
            about.append(f"Policy {wm.focus_policy['ref']}")
        if wm.focus_claim and task_type == "CLAIM_DISPUTE":
            about.append(f"Claim {wm.focus_claim['ref']}")
        recalled = [{"type": "WORKING", "detail": f"About {a}"} for a in about]
        prefs = [
            f"{FACT_LABELS[f['key']]}: {f['value']}"
            for f in ctx.facts
            if f["key"] in ("contact_channel", "contact_time", "language")
        ]
        for key, value in ctx.learned:
            if key in ("contact_channel", "contact_time", "language"):
                prefs.append(f"{FACT_LABELS[key]}: {value}")
        prefs = list(dict.fromkeys(prefs))
        recalled += [{"type": "SEMANTIC", "detail": x} for x in prefs]
        summary = ctx.text.strip()[:300]
        if about:
            summary += f" ({', '.join(about)})"
        if prefs:
            summary += f" [{'; '.join(prefs)}]"
        pending = {"type": task_type, "summary": summary[:500]}
        if ctx.principal.role != "CUSTOMER" and wm.focus_customer:
            pending["customerId"] = wm.focus_customer["id"]
        wm.pending_action = pending
        return EngineResult("", "", 0, pending=pending, recalled=recalled, event="Offered to raise a request")

    async def _h_my_tasks(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        tasks = await ctx.list_tasks()
        if not tasks:
            return EngineResult("There are no requests on record.", "", 0, event="Checked requests")
        lines = [
            f"• {t['type'].replace('_', ' ').lower()} — {t['status'].lower()} ({_date(t.get('createdAt'))})"
            for t in tasks[:5]
        ]
        open_n = sum(1 for t in tasks if t["status"] == "OPEN")
        return EngineResult(
            f"{open_n} open of {len(tasks)} request(s). Most recent:\n" + "\n".join(lines),
            "",
            0,
            event="Checked requests",
        )

    # ------------------------------------------------------------------------------------- staff

    async def _h_my_customers(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        if not ctx.directory:
            return EngineResult("I couldn't find any customers for you.", "", 0)
        ctx.wm.last_list = {
            "kind": "customer",
            "items": [{"id": c["id"], "ref": c["name"]} for c in ctx.directory[:10]],
        }
        lines = [f"{n}. {c['name']}" for n, c in enumerate(ctx.directory[:10], 1)]
        more = f"\n…and {len(ctx.directory) - 10} more." if len(ctx.directory) > 10 else ""
        return EngineResult(
            "Your customers:\n" + "\n".join(lines) + more + "\n\nSay “switch to <name>” to focus on one.",
            "",
            0,
            event="Listed customers",
        )

    async def _h_focus_customer(self, ctx: EngineContext, ents: Entities) -> EngineResult:
        wm = ctx.wm
        customer = ents.customer
        if (
            customer is None
            and ents.ordinal is not None
            and wm.last_list
            and wm.last_list["kind"] == "customer"
        ):
            items = wm.last_list["items"]
            if -len(items) <= ents.ordinal < len(items):
                customer = {"id": items[ents.ordinal]["id"], "name": items[ents.ordinal]["ref"]}
        if customer is None:
            return EngineResult("I couldn't find that customer among the ones you can see.", "", 0)
        wm.focus_customer = customer
        wm.focus_policy = wm.focus_claim = wm.focus_kind = None
        return EngineResult(
            f"Now working on {customer['name']}. Ask for their policies, claims or payments.",
            "",
            0,
            recalled=[{"type": "WORKING", "detail": f"Focus: customer {customer['name']}"}],
            event=f"Worked on customer {customer['name']}",
        )

    # ------------------------------------------------------------------------------------- memory

    async def _h_memory_recall(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        if not ctx.episodes:
            return EngineResult("I don't have any earlier conversations with you yet.", "", 0)
        lines = [f"• {e['date']}: {e['summary']}" for e in ctx.episodes]
        recalled = [
            {"type": "EPISODIC", "detail": f"{e['date']}: {e['summary']}"[:200]} for e in ctx.episodes
        ]
        return EngineResult(
            "Here's what we talked about before:\n" + "\n".join(lines), "", 0, recalled=recalled
        )

    async def _h_memory_profile(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        if not ctx.facts:
            return EngineResult(
                "I don't have any preferences saved for you yet. You can tell me things like "
                "“call me in the evening” or “I prefer email”.",
                "",
                0,
            )
        lines = [f"• {FACT_LABELS[f['key']]}: {f['value']}" for f in ctx.facts]
        recalled = [
            {"type": "SEMANTIC", "detail": f"{FACT_LABELS[f['key']]}: {f['value']}"} for f in ctx.facts
        ]
        return EngineResult(
            "Here's what I remember about you:\n" + "\n".join(lines) + "\n\nSay “forget me” to clear it.",
            "",
            0,
            recalled=recalled,
        )

    async def _h_memory_forget(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        ctx.wm.focus_customer = ctx.wm.focus_policy = ctx.wm.focus_claim = ctx.wm.last_list = None
        return EngineResult(
            "Done — I've forgotten your saved preferences and our earlier conversations.",
            "",
            0,
            forget_all=True,
        )

    async def _h_remember(self, ctx: EngineContext, _e: Entities) -> EngineResult:
        if ctx.learned:
            said = "; ".join(f"{FACT_LABELS[k].lower()}: {v}" for k, v in ctx.learned)
            return EngineResult(f"Got it — I'll remember that ({said}).", "", 0, event="Shared a preference")
        note = extract_note(ctx.text)
        if note is None:
            return EngineResult(
                "I can remember things like your preferred name, how and when to contact you, your "
                "language or city. I don't keep health, ID or payment details.",
                "",
                0,
            )
        return EngineResult(
            f"Got it — I'll remember: “{note}”.", "", 0, note=note, event="Asked me to remember a note"
        )


async def _no_task(
    _t: str, _s: str, _c: str | None
) -> dict[str, Any]:  # pragma: no cover - plans never escalate
    raise RuntimeError("list_plans does not create tasks")


def today(now: datetime) -> str:
    return now.date().isoformat()
