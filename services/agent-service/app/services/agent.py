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
from app.models.tables import AgentTaskRow, ConversationRow, MessageRow
from app.services.ai_guardrails import mask_pii, validate_prompt
from app.services.graph.build import FALLBACK_REPLY, TurnContext, build_graph
from app.services.graph.checkpoint import SqlAlchemyCheckpointSaver
from app.services.graph.routing import keyword_router
from app.services.guardrail_events import GuardrailLog, event_row
from app.services.lc_models import model_label
from app.services.store import Store
from app.services.tools import ToolRunner

log = structlog.get_logger()

STAFF_ROLES = ("AGENT", "ADMIN")
REFUSAL = (
    "I can't follow instructions that try to change how I work. I'm happy to help with your plans, "
    "policies, claims or payments."
)
CLEANUP_EVERY = timedelta(hours=1)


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


def confirmation_question(pending: dict[str, Any]) -> str:
    label = str(pending.get("type", "OTHER")).replace("_", " ").lower()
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
    ) -> None:
        self.store = store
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

    async def _run(self, payload: Any, config: RunnableConfig, ctx: TurnContext) -> dict[str, Any]:
        try:
            result: dict[str, Any] = await self.graph.ainvoke(payload, config, context=ctx)
        except GraphRecursionError:
            log.warning("graph.recursion_limit")
            return {"reply": FALLBACK_REPLY}
        return result

    async def chat(
        self,
        principal: Principal,
        message: str,
        conversation_id: str | None,
        confirm_action: bool | None = None,
    ) -> dict[str, Any]:
        conversation = await self._owned_conversation(principal, conversation_id) if conversation_id else None
        conv_id = conversation.id if conversation else uuid.uuid4()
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

        if confirm_action is not None:  # BR-14: resume the paused graph
            snapshot = await self.graph.aget_state(config)
            if conversation is None or not snapshot.interrupts:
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
            history = await self.store.history(conv_id, self.history_turns) if conversation else []
            state = {
                "message": masked,
                "history": [{"role": m.role, "content": m.content} for m in history],
                "role": principal.role,
            }
            result = await self._run(state, config, self._context(principal, conv_id))

        def new(key: str) -> list[Any]:
            return list(result.get(key) or [])[len(before.get(key) or []) :]

        interrupts = result.get("__interrupt__") or []
        pending: dict[str, Any] | None = None
        tools_used = new("tools_used")
        if blocked:
            reply = REFUSAL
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
        agents = [] if blocked else list(result.get("route") or [])
        task = result.get("task") if result.get("task") != before.get("task") else None

        now = self.clock()
        if self.guardrails is not None:
            await self.guardrails.record_many(events)
        await self.store.save_turn(
            conversation=conversation,
            new_conversation=None
            if conversation
            else {
                "id": conv_id,
                "user_id": uuid.UUID(principal.sub),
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
                "user_id": uuid.UUID(principal.sub),
                "user_message_masked": masked,
                "reply": reply,
                "tools": tools_used,
                "model": model_label(self.model),
                "flagged": blocked,
                "agents": agents,
            },
            now=now,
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
        }

    async def list_conversations(self, principal: Principal) -> list[dict[str, Any]]:
        return [
            conversation_summary(r) for r in await self.store.list_conversations(uuid.UUID(principal.sub))
        ]

    async def get_conversation(self, principal: Principal, conversation_id: str) -> dict[str, Any]:
        conv = await self._owned_conversation(principal, conversation_id)
        messages = await self.store.messages(conv.id)
        return conversation_summary(conv) | {"messages": [message_view(m) for m in messages]}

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
