"""The assistant: guardrails → multi-agent graph (ADR-0013) → persisted, audited reply. Plus task rules."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from app.core import errors
from app.core.security import Principal
from app.models.tables import FACT_KEYS, AgentTaskRow, ConversationRow, MessageRow
from app.services.ai_guardrails import mask_pii, validate_prompt
from app.services.chatbot.engine import ChatEngine, EngineContext, EngineResult
from app.services.chatbot.memory import (
    FACT_LABELS,
    WorkingMemory,
    extract_facts,
    memory_block,
    summarise,
)
from app.services.graph.build import FALLBACK_REPLY, TurnContext, build_graph
from app.services.graph.checkpoint import SqlAlchemyCheckpointSaver
from app.services.graph.routing import keyword_router
from app.services.guardrail_events import GuardrailLog, event_row
from app.services.lc_models import model_label
from app.services.memory_store import MemoryStore
from app.services.store import Store
from app.services.tools import ToolRunner

log = structlog.get_logger()

STAFF_ROLES = ("AGENT", "ADMIN")
REFUSAL = (
    "I can't follow instructions that try to change how I work. I'm happy to help with your plans, "
    "policies, claims or payments."
)
CLEANUP_EVERY = timedelta(hours=1)
ENGINE_LABEL = "nexora-engine"


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


def task_view(row: AgentTaskRow) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "conversationId": str(row.conversation_id) if row.conversation_id else None,
        "customerId": str(row.customer_id),
        "assignedAgentId": str(row.assigned_agent_id) if row.assigned_agent_id else None,
        "type": row.type,
        "summary": row.summary,
        "status": row.status,
        "resolvedBy": str(row.resolved_by) if row.resolved_by else None,
        "resolutionNote": row.resolution_note,
        "createdAt": _iso(row.created_at),
        "resolvedAt": _iso(row.resolved_at),
    }


def message_view(row: MessageRow) -> dict[str, Any]:
    return {
        "role": row.role,
        "content": row.content,
        "citations": row.citations or [],
        "toolsUsed": row.tools_used or [],
        "createdAt": _iso(row.created_at),
    }


def conversation_summary(row: ConversationRow) -> dict[str, Any]:
    return {"id": str(row.id), "title": row.title, "updatedAt": _iso(row.updated_at)}


def _uuid_or_none(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


def _type_label(task_type: Any) -> str:
    return "general" if task_type in (None, "OTHER") else str(task_type).replace("_", " ").lower()


def task_created_reply(task: dict[str, Any]) -> str:
    label = _type_label(task.get("type"))
    return (
        f"I've raised a {label} request for our team. A human will review it and get back to you. "
        f"Reference: {task.get('id', '')}."
    )


def confirmation_question(pending: dict[str, Any]) -> str:
    label = _type_label(pending.get("type"))
    summary = str(pending.get("summary") or "").strip()
    about = f" — “{summary}”" if summary else ""
    return (
        f"I can raise a {label} request for our team{about}. A human will review it. "
        "Shall I go ahead? Please confirm or cancel."
    )


class AssistantService:
    def __init__(
        self,
        store: Store,
        model: BaseChatModel,
        tools: ToolRunner,
        saver: SqlAlchemyCheckpointSaver,
        router: Callable[..., Any] = keyword_router,
        max_steps: int = 5,
        history_turns: int = 10,
        recursion_limit: int = 40,
        checkpoint_ttl_days: int = 30,
        clock: Callable[[], datetime] = _now,
        guardrails: GuardrailLog | None = None,
        memory: MemoryStore | None = None,
        engine: ChatEngine | None = None,
        memory_retention_days: int = 180,
        episodes_recalled: int = 3,
    ) -> None:
        self.store = store
        self.memory = memory
        self.engine = engine
        self.memory_retention_days = memory_retention_days
        self.episodes_recalled = episodes_recalled
        self.model = model
        self.tools = tools
        self.saver = saver
        self.router = router
        self.graph = build_graph(saver)
        self.max_steps = max_steps
        self.history_turns = history_turns
        self.recursion_limit = recursion_limit
        self.checkpoint_ttl_days = checkpoint_ttl_days
        self.clock = clock
        self.guardrails = guardrails
        self._last_cleanup: datetime | None = None

    # ------------------------------------------------------------------------------------------- chat

    async def _owned_conversation(self, principal: Principal, conversation_id: str) -> ConversationRow:
        conv_uuid = _uuid_or_none(conversation_id)
        conv = await self.store.get_conversation(conv_uuid) if conv_uuid else None
        if conv is None or str(conv.user_id) != principal.sub:
            raise errors.conversation_not_found()  # another user's conversation: 404, never 403
        return conv

    def _context(self, principal: Principal, conv_id: uuid.UUID) -> TurnContext:
        async def create_task(task_type: str, summary: str, customer_id: str | None) -> dict[str, Any]:
            return task_view(await self._create_task(principal, conv_id, task_type, summary, customer_id))

        return TurnContext(
            principal=principal,
            runner=self.tools,
            create_task=create_task,
            model=self.model,
            router=self.router,
            max_steps=self.max_steps,
        )

    async def _cleanup(self) -> None:
        now = self.clock()
        if self._last_cleanup is None or now - self._last_cleanup >= CLEANUP_EVERY:
            self._last_cleanup = now
            removed = await self.saver.delete_expired(now, self.checkpoint_ttl_days)
            if removed:
                log.info("graph.checkpoints_expired", threads=removed)
            if self.memory is not None:  # BR-23: memory expires after MEMORY_RETENTION_DAYS
                forgotten = await self.memory.delete_expired(now, self.memory_retention_days)
                if forgotten:
                    log.info("memory.expired", rows=forgotten)

    async def _run(self, payload: Any, config: RunnableConfig, ctx: TurnContext) -> dict[str, Any]:
        try:
            result: dict[str, Any] = await self.graph.ainvoke(payload, config, context=ctx)
        except GraphRecursionError:
            log.warning("graph.recursion_limit")
            return {"reply": FALLBACK_REPLY}
        return result

    async def _recall(
        self, user_id: uuid.UUID, conv_id: uuid.UUID, conversation: ConversationRow | None
    ) -> tuple[WorkingMemory, list[dict[str, str]], list[dict[str, str]]]:
        """Load the three memories for this turn (ADR-0014): working, semantic facts, recent episodes."""
        if self.memory is None:
            return WorkingMemory(), [], []
        slots = await self.memory.working(conv_id, user_id) if conversation else None
        facts = [{"key": f.key, "value": f.value} for f in await self.memory.facts(user_id)]
        episodes = [
            {"date": e.updated_at.date().isoformat(), "summary": e.summary}
            for e in await self.memory.episodes(user_id, self.episodes_recalled, exclude=conv_id)
            if self.episodes_recalled
        ]
        return WorkingMemory.from_json(slots), facts, episodes

    async def _remember(
        self,
        principal: Principal,
        conv_id: uuid.UUID,
        wm: WorkingMemory,
        learned: list[tuple[str, str]],
        note: str | None,
        event: str,
    ) -> list[dict[str, str]]:
        """Write back working memory, new facts and the episode summary. Returns what was newly learned."""
        if self.memory is None:
            return []
        user_id, now = uuid.UUID(principal.sub), self.clock()
        out: list[dict[str, str]] = []
        for key, value in learned:
            if await self.memory.remember(user_id, key, value, "STATED", conv_id, now):
                out.append({"type": "SEMANTIC", "detail": f"{FACT_LABELS[key]}: {value}"})
        if note and await self.memory.remember(user_id, "note", note, "EXPLICIT", conv_id, now):
            out.append({"type": "SEMANTIC", "detail": f"Note: {note}"[:200]})
        wm.turns += 1
        wm.add_event(event)
        await self.memory.save_working(conv_id, user_id, wm.to_json(), now)
        if wm.events:  # small talk alone is not worth an episode
            await self.memory.save_episode(
                conv_id, user_id, principal.role, summarise(wm.events), wm.events, now
            )
        return out

    async def chat(
        self,
        principal: Principal,
        message: str,
        conversation_id: str | None,
        confirm_action: bool | None = None,
    ) -> dict[str, Any]:
        conversation = await self._owned_conversation(principal, conversation_id) if conversation_id else None
        conv_id = conversation.id if conversation else uuid.uuid4()
        user_id = uuid.UUID(principal.sub)
        thread = str(conv_id)
        config: RunnableConfig = {
            "configurable": {"thread_id": thread},
            "recursion_limit": self.recursion_limit,
        }
        actor = {"actor_id": principal.sub, "actor_role": principal.role}
        check = validate_prompt(message, max_chars=2000)
        masked = check.masked
        signals: list[str] = list(check.signals)
        events: list[dict[str, Any]] = []
        before: dict[str, Any] = {}
        result: dict[str, Any] = {}
        blocked = False
        wm, facts, episodes = await self._recall(user_id, conv_id, conversation)
        learned: list[tuple[str, str]] = []
        engine_out: EngineResult | None = None
        recalled: list[dict[str, str]] = []
        intent: dict[str, Any] | None = None

        async def list_tasks() -> list[dict[str, Any]]:
            return await self.list_tasks(principal, None)

        def engine_ctx(directory: list[dict[str, str]]) -> EngineContext:
            return EngineContext(principal, masked, wm, facts, episodes, learned, directory, list_tasks)

        if confirm_action is not None:  # BR-14: an engine escalation in working memory, else the paused graph
            if conversation is None:
                raise errors.no_pending_action()
            if wm.pending_action and self.engine is not None:
                engine_out = await self.engine.confirm(engine_ctx([]), confirm_action)
            else:
                snapshot = await self.graph.aget_state(config)
                if not snapshot.interrupts:
                    raise errors.no_pending_action()
                before = dict(snapshot.values)
                result = await self._run(
                    Command(resume=confirm_action), config, self._context(principal, conv_id)
                )
        elif not check.allowed:
            blocked = True
            log.warning("guardrail.prompt_blocked", code=check.code)
            signals.append("PROMPT_BLOCKED")
            events.append(
                event_row(
                    "PROMPT_BLOCKED",
                    "BLOCKED",
                    **actor,
                    resource_type="ASSISTANT_CHAT",
                    detail={"code": check.code, "signals": check.signals},
                )
            )
        else:
            await self._cleanup()
            if conversation is not None:
                await self.saver.adelete_thread(thread)  # a new message discards anything still pending
            learned = extract_facts(masked) if self.memory is not None else []
            if self.engine is not None:  # ADR-0014: in-house engine first, LLM graph as fallback
                directory = (
                    await self.tools.customer_directory(principal) if principal.role in STAFF_ROLES else []
                )
                ectx = engine_ctx(directory)
                engine_out = await self.engine.respond(ectx)
                if ectx.classified:
                    intent = {"name": ectx.classified[0], "confidence": ectx.classified[1]}
            if engine_out is None:
                history = await self.store.history(conv_id, self.history_turns) if conversation else []
                known = facts + [{"key": k, "value": v} for k, v in learned]
                block = memory_block(known, episodes, wm)
                if block:
                    recalled = [
                        {"type": "SEMANTIC", "detail": f"{FACT_LABELS[f['key']]}: {f['value']}"[:200]}
                        for f in known
                    ] + [
                        {"type": "EPISODIC", "detail": f"{e['date']}: {e['summary']}"[:200]} for e in episodes
                    ]
                state = {
                    "message": masked,
                    "history": [{"role": m.role, "content": m.content} for m in history],
                    "role": principal.role,
                    "memory": block,
                }
                result = await self._run(state, config, self._context(principal, conv_id))

        def new(key: str) -> list[Any]:
            return list(result.get(key) or [])[len(before.get(key) or []) :]

        interrupts = result.get("__interrupt__") or []
        pending: dict[str, Any] | None = None
        task: dict[str, Any] | None = None
        tools_used = new("tools_used")
        if blocked:
            reply = REFUSAL
        elif engine_out is not None:
            recalled = engine_out.recalled
            tools_used = list(engine_out.tools_used)
            if engine_out.confirmed and engine_out.pending:
                p = engine_out.pending
                task = task_view(
                    await self._create_task(principal, conv_id, p["type"], p["summary"], p.get("customerId"))
                )
                reply = task_created_reply(task)
            elif engine_out.pending:
                pending = {
                    "type": engine_out.pending["type"],
                    "summary": mask_pii(engine_out.pending["summary"]),
                }
                reply = confirmation_question(pending)
                tools_used.append("propose_support_task")
            else:
                reply = engine_out.reply
            if intent is None:
                intent = {"name": engine_out.intent, "confidence": engine_out.confidence}
        elif interrupts:
            value = interrupts[0].value if isinstance(interrupts[0].value, dict) else {}
            pending = {
                "type": str(value.get("type", "OTHER")),
                "summary": mask_pii(str(value.get("summary", ""))),
            }
            reply = confirmation_question(pending)
            tools_used.append("propose_support_task")
        else:
            reply = str(result.get("reply") or FALLBACK_REPLY)
            await self.saver.adelete_thread(thread)  # the turn is complete; nothing left to resume
        events += new("events")
        signals += new("signals")
        citations: dict[str, dict[str, str]] = {}
        for c in new("citations"):
            citations.setdefault(c["documentId"], c)
        cites = list(citations.values())
        agents = [] if blocked or engine_out is not None else list(result.get("route") or [])
        if engine_out is None and result.get("task") != before.get("task"):
            task = result.get("task")
        answered_by = "ENGINE" if engine_out is not None or blocked else "LLM"

        now = self.clock()
        if self.guardrails is not None:
            await self.guardrails.record_many(events)
        await self.store.save_turn(
            conversation=conversation,
            new_conversation=None
            if conversation
            else {
                "id": conv_id,
                "user_id": user_id,
                "role": principal.role,
                "title": masked[:60] or "Conversation",
            },
            user_message={"role": "user", "content": masked, "citations": [], "tools_used": []},
            assistant_message={
                "role": "assistant",
                "content": reply,
                "citations": cites,
                "tools_used": tools_used,
            },
            audit={
                "user_id": user_id,
                "user_message_masked": masked,
                "reply": reply,
                "tools": tools_used,
                "model": ENGINE_LABEL if answered_by == "ENGINE" else model_label(self.model),
                "flagged": blocked,
                "agents": agents,
            },
            now=now,
        )
        learned_out: list[dict[str, str]] = []
        if engine_out is not None and engine_out.forget_all and self.memory is not None:
            await self.memory.forget_all(user_id)  # BR-23: nothing of this turn is kept either
        elif not blocked:
            event = engine_out.event if engine_out is not None else ""
            if not event and engine_out is None and confirm_action is None:
                event = f"Asked: {masked[:60]}"
            elif not event and confirm_action is not None:
                event = "Confirmed a request" if confirm_action else "Decided not to raise a request"
            learned_out = await self._remember(
                principal, conv_id, wm, learned, engine_out.note if engine_out else None, event
            )
        return {
            "conversationId": thread,
            "reply": reply,
            "citations": cites,
            "toolsUsed": tools_used,
            "task": task,
            "pendingAction": pending,
            "agents": agents,
            "blocked": blocked,
            "guardrails": sorted(set(signals)),
            "answeredBy": answered_by,
            "intent": intent,
            "memory": {"recalled": recalled[:8], "learned": learned_out},
        }

    # ------------------------------------------------------------------------------------------- memory

    async def get_memory(self, principal: Principal) -> dict[str, Any]:
        if self.memory is None:
            return {"facts": [], "episodes": []}
        user_id = uuid.UUID(principal.sub)
        facts = [
            {"key": f.key, "label": FACT_LABELS[f.key], "value": f.value, "updatedAt": _iso(f.updated_at)}
            for f in await self.memory.facts(user_id)
        ]
        episodes = [
            {"conversationId": str(e.conversation_id), "summary": e.summary, "updatedAt": _iso(e.updated_at)}
            for e in await self.memory.episodes(user_id, 20)
        ]
        return {"facts": facts, "episodes": episodes}

    async def forget_memory(self, principal: Principal) -> None:
        if self.memory is not None:
            await self.memory.forget_all(uuid.UUID(principal.sub))
        log.info("memory.forgotten")

    async def forget_fact(self, principal: Principal, key: str) -> None:
        if key not in FACT_KEYS:
            raise errors.validation("key", "unknown memory key")
        removed = await self.memory.forget_key(uuid.UUID(principal.sub), key) if self.memory else 0
        if not removed:
            raise errors.memory_not_found()

    async def list_conversations(self, principal: Principal) -> list[dict[str, Any]]:
        return [
            conversation_summary(r) for r in await self.store.list_conversations(uuid.UUID(principal.sub))
        ]

    async def get_conversation(self, principal: Principal, conversation_id: str) -> dict[str, Any]:
        conv = await self._owned_conversation(principal, conversation_id)
        messages = await self.store.messages(conv.id)
        return conversation_summary(conv) | {"messages": [message_view(m) for m in messages]}

    async def delete_conversation(self, principal: Principal, conversation_id: str) -> None:
        conv = await self._owned_conversation(principal, conversation_id)  # not the owner → 404
        await self.store.delete_conversation(conv.id)
        await self.saver.adelete_thread(str(conv.id))
        log.info("conversation.deleted")

    # ------------------------------------------------------------------------------------------- tasks

    async def _create_task(
        self, principal: Principal, conv_id: uuid.UUID, task_type: str, summary: str, customer_id: str | None
    ) -> AgentTaskRow:
        if principal.role == "CUSTOMER":
            customer = uuid.UUID(principal.sub)
            assigned = _uuid_or_none(principal.agent_id)
        else:
            customer = _uuid_or_none(customer_id) or uuid.UUID(principal.sub)
            assigned = uuid.UUID(principal.sub) if principal.role == "AGENT" else None
        return await self.store.create_task(
            conversation_id=conv_id,
            customer_id=customer,
            assigned_agent_id=assigned,
            type=task_type,
            summary=mask_pii(summary),
            created_at=self.clock(),
        )

    async def list_tasks(self, principal: Principal, status: str | None) -> list[dict[str, Any]]:
        me = uuid.UUID(principal.sub)
        if principal.role == "CUSTOMER":
            rows = await self.store.list_tasks(customer_id=me, status=status)
        elif principal.role == "AGENT":
            rows = await self.store.list_tasks(agent_id=me, status=status)
        elif principal.role == "ADMIN":
            rows = await self.store.list_tasks(status=status)
        else:
            raise errors.forbidden()
        return [task_view(r) for r in rows]

    async def resolve_task(
        self, principal: Principal, task_id: str, decision: str, note: str
    ) -> dict[str, Any]:
        if principal.role not in STAFF_ROLES:
            raise errors.forbidden("Only agents and admins can resolve tasks")
        task_uuid = _uuid_or_none(task_id)
        row = await self.store.get_task(task_uuid) if task_uuid else None
        if row is None or task_uuid is None:
            raise errors.task_not_found()
        if principal.role == "AGENT" and str(row.assigned_agent_id) != principal.sub:
            raise errors.forbidden("This task belongs to a customer who is not assigned to you")
        if row.status != "OPEN":
            raise errors.invalid_state("Task is not OPEN")
        updated = await self.store.resolve_task(
            task_uuid, decision, uuid.UUID(principal.sub), note, self.clock()
        )
        if updated is None:
            raise errors.invalid_state("Task is not OPEN")
        log.info("task.resolved", taskId=task_id, decision=decision)
        return task_view(updated)
