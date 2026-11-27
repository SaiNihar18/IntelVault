"""Hybrid retrieval: pgvector similarity + Postgres full-text search, fused with RRF.

1. Vector search: cosine distance on ``embedding_vector`` via the HNSW index,
   restricted to vectors produced by the active embedding model.
2. Keyword search: ``ts_rank_cd`` over the generated ``content_tsv`` column,
   with the question's terms OR-ed so partial matches still count.
3. Reciprocal Rank Fusion merges the two rankings without needing their scores
   to be on the same scale.
4. Optionally, Cohere reranks the fused candidates.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Text, cast, func, select, text
from sqlalchemy.dialects.postgresql import TSQUERY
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


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    document_filename: str
    version_number: int
    page_number: int | None
    source_type: str | None
    score: float  # final ranking score: rerank relevance if reranked, else RRF
    vector_score: float | None  # cosine similarity to the question, if it was a vector candidate
    lexical_score: float | None  # full-text rank, if it matched the keyword search
    content: str
    chunk_metadata: dict[str, object]
    rerank_score: float | None = None


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[UUID]],
    k: int = 60,
    weights: Sequence[float] | None = None,
) -> dict[UUID, float]:
    """Combine ranked lists: each item scores sum(weight / (k + rank)) over the lists it appears in.

    Uses ranks only, so a cosine similarity and a text-search rank never need to
    be put on the same scale. k dampens the advantage of the very top ranks;
    weights let one list count for more than another.
    """
    weights = weights or [1.0] * len(rankings)
    scores: dict[UUID, float] = {}
    for ranking, weight in zip(rankings, weights, strict=True):
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + weight / (k + rank)
    return scores


async def _cohere_rerank(query: str, documents: list[str]) -> list[dict]:
    """Return Cohere rerank results, or [] so retrieval falls back to fused order."""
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


def _scope_filters(workspace_id: UUID, document_ids: list[UUID] | None) -> list:
    conditions = [Document.workspace_id == workspace_id, Document.status == "ready"]
    if document_ids:
        conditions.append(Document.id.in_(document_ids))
    return conditions


async def _vector_candidates(
    session: AsyncSession,
    *,
    query_vector: list[float],
    model_name: str,
    conditions: list,
    limit: int,
) -> list[tuple[UUID, float]]:
    # pgvector >= 0.8: keep scanning the HNSW graph until enough rows pass the
    # workspace filter, instead of returning fewer than `limit` results.
    await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    distance = DocumentChunk.embedding_vector.cosine_distance(query_vector)
    rows = await session.execute(
        select(DocumentChunk.id, distance.label("distance"))
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(
            *conditions,
            DocumentChunk.embedding_vector.is_not(None),
            DocumentChunk.embedding_model == model_name,
        )
        # Ties are broken by filename and position, not by the random chunk id, so the
        # same documents give the same ranking even after they are re-uploaded.
        .order_by(distance, Document.filename, DocumentChunk.chunk_index)
        .limit(limit)
    )
    # relaxed_order can return rows slightly out of order; re-sort exactly.
    # Stable sort keeps the SQL tie order for equal similarities.
    return sorted(((row.id, 1.0 - float(row.distance)) for row in rows), key=lambda item: -item[1])


async def _keyword_candidates(
    session: AsyncSession,
    *,
    question: str,
    conditions: list,
    limit: int,
) -> list[tuple[UUID, float]]:
    # plainto_tsquery ANDs every term; swap to OR so a question matches passages
    # containing some of its words, then let ts_rank_cd reward the best coverage.
    any_terms = cast(
        func.replace(cast(func.plainto_tsquery("english", question), Text), "&", "|"),
        TSQUERY,
    )
    rank = func.ts_rank_cd(DocumentChunk.content_tsv, any_terms)
    rows = await session.execute(
        select(DocumentChunk.id, rank.label("rank"))
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(*conditions, DocumentChunk.content_tsv.op("@@")(any_terms))
        .order_by(rank.desc(), Document.filename, DocumentChunk.chunk_index)
        .limit(limit)
    )
    return [(row.id, float(row.rank)) for row in rows]


async def _load_chunks(session: AsyncSession, chunk_ids: list[UUID]) -> dict[UUID, tuple]:
    rows = await session.execute(
        select(
            DocumentChunk.id,
            DocumentChunk.content,
            DocumentChunk.chunk_metadata,
            Document.id.label("document_id"),
            Document.filename,
            DocumentVersion.version_number,
        )
        .join(Document, DocumentChunk.document_id == Document.id)
        .join(DocumentVersion, DocumentChunk.document_version_id == DocumentVersion.id)
        .where(DocumentChunk.id.in_(chunk_ids))
    )
    return {row.id: tuple(row) for row in rows}


async def _first_chunks_of(
    session: AsyncSession, conditions: list, limit: int
) -> list[UUID]:
    rows = await session.execute(
        select(DocumentChunk.id)
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(*conditions)
        .order_by(Document.created_at, DocumentChunk.chunk_index)
        .limit(limit)
    )
    return [row.id for row in rows]


async def retrieve_relevant_chunks(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    question: str,
    top_k: int | None = None,
    document_ids: list[UUID] | None = None,
) -> list[RetrievedChunk]:
    top_k = top_k or settings.RETRIEVAL_TOP_K
    mode = settings.RETRIEVAL_MODE
    candidates = max(settings.RETRIEVAL_CANDIDATES, top_k)
    conditions = _scope_filters(workspace_id, document_ids)

    vector_hits: list[tuple[UUID, float]] = []
    keyword_hits: list[tuple[UUID, float]] = []
    if mode in {"hybrid", "vector"}:
        provider = get_embedding_provider()
        query_vector = (await provider.embed_texts([question]))[0]
        vector_hits = await _vector_candidates(
            session,
            query_vector=query_vector,
            model_name=provider.model_name,
            conditions=conditions,
            limit=candidates,
        )
    if mode in {"hybrid", "keyword"}:
        keyword_hits = await _keyword_candidates(session, question=question, conditions=conditions, limit=candidates)

    fused = reciprocal_rank_fusion(
        [[cid for cid, _ in vector_hits], [cid for cid, _ in keyword_hits]],
        k=settings.RETRIEVAL_RRF_K,
        weights=[1.0, settings.RETRIEVAL_KEYWORD_WEIGHT],
    )
    # Stable sort: equal fused scores keep their deterministic insertion order.
    ranked_ids = sorted(fused, key=lambda cid: -fused[cid])

    if not ranked_ids and document_ids:
        # The user pinned specific documents but nothing matched the question
        # (e.g. "summarise this"): fall back to their opening chunks.
        ranked_ids = await _first_chunks_of(session, conditions, top_k)
        fused = {cid: 0.0 for cid in ranked_ids}
    if not ranked_ids:
        return []

    use_rerank = bool(settings.COHERE_API_KEY)
    pool = ranked_ids[: RERANK_CANDIDATES if use_rerank else top_k]
    details = await _load_chunks(session, pool)
    vector_scores = dict(vector_hits)
    keyword_scores = dict(keyword_hits)

    chunks: list[RetrievedChunk] = []
    for cid in pool:
        if cid not in details:
            continue
        _, content, metadata, doc_id, filename, version_number = details[cid]
        meta = dict(metadata or {})
        page = meta.get("page_number")
        source_type = meta.get("source_type")
        chunks.append(
            RetrievedChunk(
                chunk_id=cid,
                document_id=doc_id,
                document_filename=filename,
                version_number=version_number,
                page_number=int(page) if page is not None else None,
                source_type=str(source_type) if source_type is not None else None,
                score=fused[cid],
                vector_score=vector_scores.get(cid),
                lexical_score=keyword_scores.get(cid),
                content=content,
                chunk_metadata=meta,
            )
        )

    if use_rerank and len(chunks) > 1:
        results = await _cohere_rerank(question, [c.content for c in chunks])
        if results:
            by_index = {r.get("index"): r.get("relevance_score") for r in results}
            for i, chunk in enumerate(chunks):
                relevance = by_index.get(i)
                chunk.rerank_score = float(relevance) if relevance is not None else 0.0
                chunk.score = chunk.rerank_score
            chunks.sort(key=lambda c: -c.score)

    return chunks[:top_k]
