"""/assistant routes — thin: validation + auth here, rules in AssistantService."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from app.core.security import Principal, require_user
from app.schemas.assistant import ChatRequest, ResolveRequest, TaskStatus
from app.services.agent import AssistantService

router = APIRouter(prefix="/assistant", tags=["assistant"])
User = Annotated[Principal, Depends(require_user)]


def _svc(request: Request) -> AssistantService:
    svc: AssistantService = request.app.state.assistant
    return svc


@router.post("/chat")
async def chat(body: ChatRequest, user: User, request: Request) -> dict[str, Any]:
    conv = str(body.conversationId) if body.conversationId else None
    return await _svc(request).chat(user, body.message, conv)


@router.get("/conversations")
async def conversations(user: User, request: Request) -> dict[str, Any]:
    return {"items": await _svc(request).list_conversations(user)}


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: str, user: User, request: Request) -> dict[str, Any]:
    return await _svc(request).get_conversation(user, conversation_id)


@router.get("/tasks")
async def tasks(
    user: User, request: Request, status: Annotated[TaskStatus | None, Query()] = None
) -> dict[str, Any]:
    return {"items": await _svc(request).list_tasks(user, status)}


@router.post("/tasks/{task_id}/resolve")
async def resolve(task_id: str, body: ResolveRequest, user: User, request: Request) -> dict[str, Any]:
    return await _svc(request).resolve_task(user, task_id, body.decision, body.note)
