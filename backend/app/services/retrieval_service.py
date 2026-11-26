import logging
import math
import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.http import UpstreamError, request_json
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.document_version import DocumentVersion
from app.services.embedding_service import get_embedding_provider

logger = logging.getLogger(__name__)

COHERE_RERANK_URL = "https://api.cohere.com/v1/rerank"
RERANK_CANDIDATES = 20


async def _cohere_rerank(query: str, documents: list[str]) -> list[dict]:
    """Return Cohere rerank results, or [] so retrieval falls back to hybrid order."""
    try:
        body = await request_json(
            "POST",
            COHERE_RERANK_URL,
            service="cohere-rerank",
            json={"model": settings.COHERE_RERANK_MODEL, "query": query, "documents": documents},
            headers={"Authorization": f"Bearer {settings.COHERE_API_KEY}"},
            timeout=10.0,
            max_retries=1,
        )
    except UpstreamError as exc:
        logger.warning("cohere_rerank_failed", extra={"error": str(exc)})
        return []
    results = body.get("results") if isinstance(body, dict) else None
    return results if isinstance(results, list) else []


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    document_filename: str
    version_number: int
    page_number: int | None
    source_type: str | None
    score: float
    vector_score: float
    lexical_score: float
    content: str
    chunk_metadata: dict[str, object]


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _lexical_overlap_score(query: str, content: str) -> float:
    query_tokens = _tokenize(query)
    if not query_tokens:
        return 0.0
    content_tokens = _tokenize(content)
    if not content_tokens:
        return 0.0
    shared = len(query_tokens.intersection(content_tokens))
    return shared / len(query_tokens)


async def retrieve_relevant_chunks(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    question: str,
    top_k: int | None = None,
    min_score: float | None = None,
    document_ids: list[UUID] | None = None,
) -> list[RetrievedChunk]:
    latest_versions_subquery = (
        select(
            DocumentVersion.document_id.label("document_id"),
            func.max(DocumentVersion.version_number).label("version_number"),
        )
        .group_by(DocumentVersion.document_id)
        .subquery()
    )

    conditions = [
        Document.workspace_id == workspace_id,
        Document.status == "ready",
        DocumentVersion.status == "ready",
    ]
    if document_ids:
        conditions.append(Document.id.in_(document_ids))

    result = await session.execute(
        select(
            DocumentChunk.id,
            DocumentChunk.embedding,
            DocumentChunk.content,
            DocumentChunk.chunk_metadata,
            Document.id.label("document_id"),
            Document.filename.label("document_filename"),
            DocumentVersion.version_number.label("version_number"),
        )
        .join(DocumentVersion, DocumentChunk.document_version_id == DocumentVersion.id)
        .join(Document, DocumentChunk.document_id == Document.id)
        .join(
            latest_versions_subquery,
            (latest_versions_subquery.c.document_id == DocumentVersion.document_id)
            & (latest_versions_subquery.c.version_number == DocumentVersion.version_number),
        )
        .where(*conditions)
    )

    rows = result.all()
    if not rows:
        return []

    effective_top_k = top_k if top_k is not None else settings.RETRIEVAL_TOP_K
    effective_min_score = min_score if min_score is not None else settings.RETRIEVAL_MIN_SCORE
    lexical_weight = settings.RETRIEVAL_LEXICAL_WEIGHT

    query_embedding = (await get_embedding_provider().embed_texts([question]))[0]
    query_norm = math.sqrt(sum(a * a for a in query_embedding))
    scored: list[RetrievedChunk] = []

    all_chunks_for_docs: list[RetrievedChunk] = []

    for chunk_id, embedding, content, chunk_metadata, doc_id, doc_filename, version_number in rows:
        metadata = dict(chunk_metadata or {})

        # Inlined cosine similarity using precomputed query norm for speed
        dot = sum(a * b for a, b in zip(query_embedding, embedding, strict=False))
        right_norm = math.sqrt(sum(b * b for b in embedding))
        similarity = (dot / (query_norm * right_norm)) if (query_norm > 0 and right_norm > 0) else 0.0

        lexical_score = _lexical_overlap_score(question, content)
        hybrid_score = ((1.0 - lexical_weight) * similarity) + (lexical_weight * lexical_score)

        page_number = metadata.get("page_number")
        source_type = metadata.get("source_type")
        retrieved_chunk = RetrievedChunk(
            chunk_id=chunk_id,
            document_id=doc_id,
            document_filename=doc_filename,
            version_number=version_number,
            page_number=int(page_number) if page_number is not None else None,
            source_type=str(source_type) if source_type is not None else None,
            score=hybrid_score,
            vector_score=similarity,
            lexical_score=lexical_score,
            content=content,
            chunk_metadata=metadata,
        )
        all_chunks_for_docs.append(retrieved_chunk)

        # When documents are explicitly selected, do not discard them via min_score threshold
        if hybrid_score >= effective_min_score or bool(document_ids):
            scored.append(retrieved_chunk)

    if not scored and document_ids and all_chunks_for_docs:
        scored = all_chunks_for_docs

    scored.sort(key=lambda item: item.score, reverse=True)
    candidates = scored[:RERANK_CANDIDATES]

    if settings.COHERE_API_KEY and candidates:
        results = await _cohere_rerank(question, [c.content for c in candidates])

        if results:
            reranked: list[RetrievedChunk] = []
            for res in results:
                idx = res["index"]
                score = res["relevance_score"]
                if 0 <= idx < len(candidates):
                    cand = candidates[idx]
                    cand.score = score
                    reranked.append(cand)

            ranked_ids = {c.chunk_id for c in reranked}
            for cand in candidates:
                if cand.chunk_id not in ranked_ids:
                    cand.score = 0.0
                    reranked.append(cand)

            reranked.sort(key=lambda item: item.score, reverse=True)
            return reranked[:effective_top_k]

    return scored[:effective_top_k]
