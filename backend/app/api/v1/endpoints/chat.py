from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_workspace_permission
from app.core.permissions import Permission
from app.core.rate_limit import chat_rate_limit
from app.models.user import User
from app.models.workspace_membership import WorkspaceMembership
from app.schemas.chat import (
    ChatAskRequest,
    ChatMessageListResponse,
    ChatMessagePublic,
    ChatResponse,
    ChatSessionListResponse,
    ChatSessionPublic,
    ChatSessionUpdate,
)
from app.schemas.quality import FeedbackRequest, FeedbackResponse
from app.services import chat_service

router = APIRouter(prefix="/workspaces/{workspace_id}/chat", tags=["chat"])


@router.get("/sessions", response_model=ChatSessionListResponse)
async def list_sessions(
    workspace_id: UUID,
    limit: int = 20,
    _: WorkspaceMembership = Depends(require_workspace_permission(Permission.document_ask)),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ChatSessionListResponse:
    sessions = await chat_service.list_chat_sessions(
        session,
        workspace_id=workspace_id,
        user_id=current_user.id,
        limit=limit,
    )
    return ChatSessionListResponse(sessions=[ChatSessionPublic.model_validate(item) for item in sessions])


@router.get("/sessions/{chat_session_id}/messages", response_model=ChatMessageListResponse)
async def list_messages(
    workspace_id: UUID,
    chat_session_id: UUID,
    limit: int = 100,
    _: WorkspaceMembership = Depends(require_workspace_permission(Permission.document_ask)),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ChatMessageListResponse:
    messages = await chat_service.list_chat_messages(
        session,
        workspace_id=workspace_id,
        chat_session_id=chat_session_id,
        user_id=current_user.id,
        limit=limit,
    )
    return ChatMessageListResponse(
        chat_session_id=chat_session_id,
        messages=[
            ChatMessagePublic.model_validate(message).model_copy(
                update={"feedback": feedback, "feedback_enabled": enabled}
            )
            for message, feedback, enabled in messages
        ],
    )


@router.post(
    "/messages",
    response_model=ChatResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(chat_rate_limit)],
)
async def ask_chat(
    workspace_id: UUID,
    body: ChatAskRequest,
    _: WorkspaceMembership = Depends(require_workspace_permission(Permission.document_ask)),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ChatResponse:
    result = await chat_service.ask_question(
        session,
        workspace_id=workspace_id,
        user=current_user,
        question=body.question,
        chat_session_id=body.chat_session_id,
        debug_retrieval=body.debug_retrieval,
        document_ids=body.document_ids,
    )
    return ChatResponse(
        chat_session_id=result.chat_session.id,
        user_message_id=result.user_message.id,
        assistant_message_id=result.assistant_message.id,
        answer=result.answer,
        sources=[
            {
                "ref": item.ref,
                "chunk_id": item.chunk.chunk_id,
                "document_id": item.chunk.document_id,
                "document_filename": item.chunk.document_filename,
                "version_number": item.chunk.version_number,
                "page_number": item.chunk.page_number,
                "source_type": item.chunk.source_type,
                "section": item.chunk.chunk_metadata.get("section"),
                "score": item.chunk.score,
                "content": item.chunk.content,
            }
            for item in result.sources
        ],
        retrieval_debug=result.retrieval_debug,
    )


@router.patch("/sessions/{chat_session_id}", response_model=ChatSessionPublic)
async def rename_session(
    workspace_id: UUID,
    chat_session_id: UUID,
    body: ChatSessionUpdate,
    _: WorkspaceMembership = Depends(require_workspace_permission(Permission.document_ask)),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ChatSessionPublic:
    updated = await chat_service.rename_chat_session(
        session,
        workspace_id=workspace_id,
        chat_session_id=chat_session_id,
        user_id=current_user.id,
        title=body.title,
    )
    return ChatSessionPublic.model_validate(updated)


@router.delete("/sessions/{chat_session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    workspace_id: UUID,
    chat_session_id: UUID,
    _: WorkspaceMembership = Depends(require_workspace_permission(Permission.document_ask)),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    await chat_service.delete_chat_session(
        session,
        workspace_id=workspace_id,
        chat_session_id=chat_session_id,
        user_id=current_user.id,
    )



@router.post("/messages/{message_id}/feedback", response_model=FeedbackResponse)
async def rate_answer(
    workspace_id: UUID,
    message_id: UUID,
    body: FeedbackRequest,
    _: WorkspaceMembership = Depends(require_workspace_permission(Permission.document_ask)),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FeedbackResponse:
    """Mark one of your own answers as helpful (1) or not (-1); 0 clears the rating."""
    feedback = await chat_service.set_feedback(
        session,
        workspace_id=workspace_id,
        message_id=message_id,
        user_id=current_user.id,
        rating=body.rating,
    )
    return FeedbackResponse(message_id=str(message_id), feedback=feedback)
