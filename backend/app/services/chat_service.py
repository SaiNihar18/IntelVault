from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import IntelVaultError
from app.db.session import async_session_maker
from app.models.chat_message import ChatMessage
from app.models.chat_metric import ChatMetric
from app.models.chat_session import ChatSession
from app.models.document import Document
from app.models.user import User
from app.models.workspace import Workspace
from app.services import audit_service
from app.services.embedding_service import get_embedding_provider
from app.services.llm_service import NOT_IN_DOCUMENTS, ChatTurn, get_chat_completion_provider
from app.services.retrieval_service import RetrievedChunk, retrieve_relevant_chunks

# A question and its answer are saved in one transaction, so they share the same
# created_at (Postgres now() is the transaction start). Break the tie so the
# answer always sorts after its question.
_ANSWER_AFTER_QUESTION = case((ChatMessage.role == "assistant", 1), else_=0)


logger = logging.getLogger(__name__)


class ChatSessionNotFoundError(IntelVaultError):
    def __init__(self) -> None:
        super().__init__("Chat session not found", status_code=404)


@dataclass(slots=True)
class ChatTurnResult:
    chat_session: ChatSession
    user_message: ChatMessage
    assistant_message: ChatMessage
    sources: list[CitedSource]
    answer: str
    retrieval_debug: dict[str, object] | None


async def _get_chat_session(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    chat_session_id: UUID,
    user_id: UUID,
) -> ChatSession:
    result = await session.execute(
        select(ChatSession).where(
            ChatSession.id == chat_session_id,
            ChatSession.workspace_id == workspace_id,
            ChatSession.created_by_user_id == user_id,
        )
    )
    chat_session = result.scalar_one_or_none()
    if chat_session is None:
        raise ChatSessionNotFoundError()
    return chat_session


async def _create_chat_session(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user: User,
    title: str,
) -> ChatSession:
    chat_session = ChatSession(
        workspace_id=workspace_id,
        created_by_user_id=user.id,
        title=title[:200],
    )
    session.add(chat_session)
    await session.flush()
    return chat_session


GREETINGS = frozenset(
    {"hi", "hello", "hey", "hey there", "yo", "greetings", "good morning", "good afternoon", "good evening"}
)


@dataclass(slots=True)
class CitedSource:
    ref: int  # the [n] number used in the answer text
    chunk: RetrievedChunk


async def _recent_history(session: AsyncSession, chat_session_id: UUID) -> list[ChatTurn]:
    """The last few messages of the session, oldest first, as conversation context."""
    limit = settings.CHAT_HISTORY_MESSAGES
    if limit <= 0:
        return []
    rows = await session.execute(
        select(ChatMessage.role, ChatMessage.content)
        .where(ChatMessage.chat_session_id == chat_session_id)
        .order_by(ChatMessage.created_at.desc(), _ANSWER_AFTER_QUESTION.desc())
        .limit(limit)
    )
    return [ChatTurn(role=role, content=content) for role, content in reversed(rows.all())]


def _passage(chunk: RetrievedChunk) -> str:
    where = chunk.document_filename
    section = chunk.chunk_metadata.get("section")
    if section:
        where += f" - {section}"
    if chunk.page_number:
        where += f" (page {chunk.page_number})"
    return f"Source: {where}\n{chunk.content}"


def _best_similarity(chunks: list[RetrievedChunk]) -> float | None:
    scores = [c.vector_score for c in chunks if c.vector_score is not None]
    return max(scores) if scores else None


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


async def _record_failure(workspace_id: UUID, user_id: UUID, exc: Exception, total_ms: float) -> None:
    """Record a failed question in its own transaction (the request's one was rolled back)."""
    try:
        async with async_session_maker() as metrics_session:
            metrics_session.add(
                ChatMetric(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    status="error",
                    error_type=type(exc).__name__,
                    total_ms=total_ms,
                )
            )
            await metrics_session.commit()
    except Exception:
        # Monitoring must never turn one failure into two.
        logger.exception("chat_metric_failure_record_failed")


async def ask_question(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user: User,
    question: str,
    chat_session_id: UUID | None = None,
    debug_retrieval: bool = False,
    document_ids: list[UUID] | None = None,
) -> ChatTurnResult:
    started = time.perf_counter()
    # Read before anything can fail: a rollback expires loaded objects, and
    # re-loading user.id afterwards would need I/O that async SQLAlchemy forbids.
    user_id = user.id
    try:
        return await _answer_question(
            session,
            workspace_id=workspace_id,
            user=user,
            question=question,
            chat_session_id=chat_session_id,
            debug_retrieval=debug_retrieval,
            document_ids=document_ids,
            started=started,
        )
    except ChatSessionNotFoundError:
        raise
    except Exception as exc:
        await session.rollback()
        await _record_failure(workspace_id, user_id, exc, _ms(started))
        raise


async def _answer_question(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user: User,
    question: str,
    chat_session_id: UUID | None,
    debug_retrieval: bool,
    document_ids: list[UUID] | None,
    started: float,
) -> ChatTurnResult:
    if chat_session_id is None:
        chat_session = await _create_chat_session(session, workspace_id=workspace_id, user=user, title=question)
        history: list[ChatTurn] = []
    else:
        chat_session = await _get_chat_session(
            session,
            workspace_id=workspace_id,
            chat_session_id=chat_session_id,
            user_id=user.id,
        )
        history = await _recent_history(session, chat_session.id)

    user_sources = []
    if document_ids:
        doc_result = await session.execute(
            select(Document).where(
                Document.id.in_(document_ids),
                Document.workspace_id == workspace_id,
            )
        )
        for doc in doc_result.scalars().all():
            user_sources.append({"document_id": str(doc.id), "document_filename": doc.filename})

    user_message = ChatMessage(
        chat_session_id=chat_session.id,
        role="user",
        content=question,
        sources=user_sources or None,
    )
    session.add(user_message)
    await session.flush()

    workspace = (await session.execute(select(Workspace).where(Workspace.id == workspace_id))).scalar_one_or_none()
    workspace_name = workspace.name if workspace else "Unknown"
    document_count = (
        await session.execute(select(func.count(Document.id)).where(Document.workspace_id == workspace_id))
    ).scalar() or 0

    provider = get_chat_completion_provider()
    is_greeting = question.lower().strip().rstrip("?.!") in GREETINGS

    retrieval_question = question
    retrieved: list[RetrievedChunk] = []
    best_similarity: float | None = None
    gated = False
    condense_ms: float | None = None
    retrieval_ms: float | None = None
    if not is_greeting:
        # "What about the Mini?" retrieves nothing useful on its own; rewrite it
        # with the conversation into a standalone question first.
        if history:
            step = time.perf_counter()
            retrieval_question = await provider.condense_question(history, question)
            condense_ms = _ms(step)
        step = time.perf_counter()
        retrieved = await retrieve_relevant_chunks(
            session,
            workspace_id=workspace_id,
            question=retrieval_question,
            top_k=settings.RETRIEVAL_TOP_K,
            document_ids=document_ids,
        )
        retrieval_ms = _ms(step)
        best_similarity = _best_similarity(retrieved)
        # Stage 1 of answerability: if nothing is even loosely similar, send no
        # passages, so the model cannot stitch an answer together from unrelated
        # text. Borderline cases are left to the model's instructions (stage 2).
        gated = (
            not document_ids
            and best_similarity is not None
            and best_similarity < settings.ANSWERABILITY_MIN_SIMILARITY
        )

    passages_for_model = [] if gated else retrieved
    step = time.perf_counter()
    generated = await provider.generate_answer(
        question,
        [_passage(c) for c in passages_for_model],
        workspace_name=workspace_name,
        document_count=document_count,
        history=history,
    )

    generation_ms = _ms(step)

    cited: list[CitedSource] = []
    if generated.used_context and passages_for_model:
        refs = generated.citations or list(range(1, len(passages_for_model) + 1))
        cited = [CitedSource(ref=n, chunk=passages_for_model[n - 1]) for n in refs]
    answer = generated.text

    retrieval_debug: dict[str, object] | None = None
    if debug_retrieval:
        retrieval_debug = {
            "top_k": settings.RETRIEVAL_TOP_K,
            "mode": settings.RETRIEVAL_MODE,
            "reranked": bool(settings.COHERE_API_KEY),
            "retrieval_question": retrieval_question,
            "best_similarity": best_similarity,
            "answerability_threshold": settings.ANSWERABILITY_MIN_SIMILARITY,
            "gated": gated,
            "used_context": generated.used_context,
            "retrieved": [
                {
                    "chunk_id": str(c.chunk_id),
                    "document_id": str(c.document_id),
                    "score": c.score,
                    "vector_score": c.vector_score,
                    "lexical_score": c.lexical_score,
                    "rerank_score": c.rerank_score,
                }
                for c in retrieved
            ],
        }

    assistant_message = ChatMessage(
        chat_session_id=chat_session.id,
        role="assistant",
        content=answer,
        sources=[
            {
                "ref": item.ref,
                "chunk_id": str(item.chunk.chunk_id),
                "document_id": str(item.chunk.document_id),
                "document_filename": item.chunk.document_filename,
                "version_number": item.chunk.version_number,
                "page_number": item.chunk.page_number,
                "source_type": item.chunk.source_type,
                "section": item.chunk.chunk_metadata.get("section"),
                "score": item.chunk.score,
            }
            for item in cited
        ],
    )
    session.add(assistant_message)
    await session.flush()
    session.add(
        ChatMetric(
            workspace_id=workspace_id,
            chat_session_id=chat_session.id,
            assistant_message_id=assistant_message.id,
            user_id=user.id,
            status="ok",
            total_ms=_ms(started),
            condense_ms=condense_ms,
            retrieval_ms=retrieval_ms,
            generation_ms=generation_ms,
            best_similarity=best_similarity,
            retrieved_count=len(retrieved),
            cited_count=len(cited),
            gated=gated,
            used_context=generated.used_context,
            declined=NOT_IN_DOCUMENTS.lower() in answer.lower(),
            follow_up_rewritten=retrieval_question != question,
            reranked=bool(settings.COHERE_API_KEY) and not is_greeting,
            llm_model=provider.model_name,
            embedding_model=None if is_greeting else get_embedding_provider().model_name,
        )
    )
    await audit_service.log_event(
        session,
        workspace_id=workspace_id,
        event_type="chat.question_asked",
        actor_user_id=user.id,
        chat_session_id=chat_session.id,
        event_metadata={
            "sources_count": len(cited),
            "used_context": generated.used_context,
            "gated": gated,
            "follow_up_rewritten": retrieval_question != question,
        },
    )
    await session.commit()
    await session.refresh(chat_session)
    await session.refresh(user_message)
    await session.refresh(assistant_message)

    return ChatTurnResult(
        chat_session=chat_session,
        user_message=user_message,
        assistant_message=assistant_message,
        sources=cited,
        answer=answer,
        retrieval_debug=retrieval_debug,
    )


async def list_chat_sessions(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    limit: int = 20,
) -> list[ChatSession]:
    safe_limit = max(1, min(limit, 100))
    result = await session.execute(
        select(ChatSession)
        .where(
            ChatSession.workspace_id == workspace_id,
            ChatSession.created_by_user_id == user_id,
        )
        .order_by(ChatSession.updated_at.desc())
        .limit(safe_limit)
    )
    return list(result.scalars().all())


async def list_chat_messages(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    chat_session_id: UUID,
    user_id: UUID,
    limit: int = 100,
) -> list[tuple[ChatMessage, int | None, bool]]:
    """Messages oldest first, each with (feedback, feedback_enabled)."""
    chat_session = await _get_chat_session(
        session,
        workspace_id=workspace_id,
        chat_session_id=chat_session_id,
        user_id=user_id,
    )
    safe_limit = max(1, min(limit, 500))
    result = await session.execute(
        select(ChatMessage, ChatMetric.feedback, ChatMetric.id.is_not(None))
        .outerjoin(ChatMetric, ChatMetric.assistant_message_id == ChatMessage.id)
        .where(ChatMessage.chat_session_id == chat_session.id)
        .order_by(ChatMessage.created_at.asc(), _ANSWER_AFTER_QUESTION.asc())
        .limit(safe_limit)
    )
    return [(message, feedback, bool(enabled)) for message, feedback, enabled in result.all()]


class FeedbackNotAvailableError(IntelVaultError):
    def __init__(self) -> None:
        super().__init__("Feedback is not available for this message", status_code=404)


async def set_feedback(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    message_id: UUID,
    user_id: UUID,
    rating: int,
) -> int | None:
    """Record 1 (helpful), -1 (not helpful) or 0 (clear) on one of the user's own answers."""
    row = (
        await session.execute(
            select(ChatMetric)
            .join(ChatMessage, ChatMetric.assistant_message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.chat_session_id == ChatSession.id)
            .where(
                ChatMessage.id == message_id,
                ChatSession.workspace_id == workspace_id,
                ChatSession.created_by_user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise FeedbackNotAvailableError()
    row.feedback = rating or None
    row.feedback_at = func.now() if rating else None
    await session.commit()
    return row.feedback


async def delete_chat_session(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    chat_session_id: UUID,
    user_id: UUID,
) -> None:
    chat_session = await _get_chat_session(
        session,
        workspace_id=workspace_id,
        chat_session_id=chat_session_id,
        user_id=user_id,
    )
    await session.delete(chat_session)
    await session.commit()


async def rename_chat_session(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    chat_session_id: UUID,
    user_id: UUID,
    title: str,
) -> ChatSession:
    chat_session = await _get_chat_session(
        session,
        workspace_id=workspace_id,
        chat_session_id=chat_session_id,
        user_id=user_id,
    )
    chat_session.title = title.strip()[:200]
    await session.commit()
    await session.refresh(chat_session)
    return chat_session

