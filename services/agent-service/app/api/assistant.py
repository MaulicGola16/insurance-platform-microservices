"""/assistant routes — thin: validation + auth here, rules in AssistantService."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response

from app.core.security import Principal, require_user
from app.schemas.assistant import ChatRequest, ResolveRequest, TaskStatus
from app.services.agent import AssistantService
from app.services.recommender import FinderRequest, Recommender

router = APIRouter(prefix="/assistant", tags=["assistant"])
User = Annotated[Principal, Depends(require_user)]


def _svc(request: Request) -> AssistantService:
    svc: AssistantService = request.app.state.assistant
    return svc


@router.post("/chat")
async def chat(body: ChatRequest, user: User, request: Request) -> dict[str, Any]:
    conv = str(body.conversationId) if body.conversationId else None
    return await _svc(request).chat(user, body.message, conv, body.confirmAction)


@router.post("/recommendations")
async def recommendations(body: FinderRequest, user: User, request: Request) -> dict[str, Any]:
    """AI policy finder (ADR-0010): ranks catalogue plans for the caller's answers. Guidance, not advice."""
    finder: Recommender = request.app.state.recommender
    return await finder.recommend(user, body)


@router.get("/conversations")
async def conversations(user: User, request: Request) -> dict[str, Any]:
    return {"items": await _svc(request).list_conversations(user)}


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: str, user: User, request: Request) -> dict[str, Any]:
    return await _svc(request).get_conversation(user, conversation_id)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, user: User, request: Request) -> Response:
    await _svc(request).delete_conversation(user, conversation_id)
    return Response(status_code=204)


@router.get("/memory")
async def memory(user: User, request: Request) -> dict[str, Any]:
    """What the assistant remembers about the caller (ADR-0014 BR-23). Always the caller's own memory."""
    return await _svc(request).get_memory(user)


@router.delete("/memory", status_code=204)
async def forget_memory(user: User, request: Request) -> Response:
    await _svc(request).forget_memory(user)
    return Response(status_code=204)


@router.delete("/memory/facts/{key}", status_code=204)
async def forget_fact(key: str, user: User, request: Request) -> Response:
    await _svc(request).forget_fact(user, key)
    return Response(status_code=204)


@router.get("/tasks")
async def tasks(
    user: User, request: Request, status: Annotated[TaskStatus | None, Query()] = None
) -> dict[str, Any]:
    return {"items": await _svc(request).list_tasks(user, status)}


@router.post("/tasks/{task_id}/resolve")
async def resolve(task_id: str, body: ResolveRequest, user: User, request: Request) -> dict[str, Any]:
    return await _svc(request).resolve_task(user, task_id, body.decision, body.note)
