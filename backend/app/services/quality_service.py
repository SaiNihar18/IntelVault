"""Workspace AI-quality monitoring: usage, latency, answer behaviour, feedback and drift.

Everything is computed from chat_metrics rows (no question or answer text) and
from chunk embeddings, so owners can monitor quality without reading members'
private conversations.

Drift indicators compare a recent window (default: last 7 days) with a baseline
(the rest of the reporting window):

- Question drift: Population Stability Index of the best retrieval similarity.
  If users start asking about things the documents do not cover, this
  distribution shifts down.
- Decline-rate shift: change in the share of questions answered with
  "not available in the documents".
- Content drift: cosine similarity between the average embedding of chunks
  added recently and of older chunks. Low similarity means new uploads are
  about different topics than the existing documents.
"""

from __future__ import annotations

import bisect
import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Float, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat_metric import ChatMetric
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services.embedding_service import get_embedding_provider

MIN_SAMPLES = 20  # per window, before a drift indicator is reported at all
MAX_ROWS = 20_000

# Conventional PSI bands: < 0.1 stable, 0.1-0.25 moderate shift, > 0.25 significant shift.
PSI_MODERATE, PSI_SIGNIFICANT = 0.1, 0.25
# Decline-rate change, in percentage points.
DECLINE_MODERATE, DECLINE_SIGNIFICANT = 10.0, 20.0
# Centroid cosine similarity between new and existing content. Heuristic bands.
CONTENT_MODERATE, CONTENT_SIGNIFICANT = 0.95, 0.85


# ---------------------------------------------------------------------------
# Statistics (pure functions)
# ---------------------------------------------------------------------------


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolated percentile (q in 0..100), or None for no data."""
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q / 100
    low, high = math.floor(pos), math.ceil(pos)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def population_stability_index(baseline: Sequence[float], recent: Sequence[float], bins: int = 10) -> float:
    """PSI = sum((r - b) * ln(r / b)) over bins cut at baseline quantiles.

    Quantile bins give each bin ~equal baseline mass, so the index reacts to
    where the recent data moved rather than to how the axis was cut.
    """
    if not baseline or not recent:
        return 0.0
    edges = sorted({percentile(baseline, 100 * i / bins) for i in range(1, bins)})

    def shares(values: Sequence[float]) -> list[float]:
        counts = [0] * (len(edges) + 1)
        for v in values:
            counts[bisect.bisect_right(edges, v)] += 1
        # Small floor so an empty bin does not make the log term infinite.
        return [max(c / len(values), 1e-4) for c in counts]

    b, r = shares(baseline), shares(recent)
    return float(sum((ri - bi) * math.log(ri / bi) for bi, ri in zip(b, r, strict=True)))


def ks_statistic(a: Sequence[float], b: Sequence[float]) -> float:
    """Two-sample Kolmogorov-Smirnov statistic: the largest gap between the two CDFs."""
    if not a or not b:
        return 0.0
    sa, sb = sorted(a), sorted(b)
    gap = 0.0
    for x in sorted(set(sa) | set(sb)):
        gap = max(gap, abs(bisect.bisect_right(sa, x) / len(sa) - bisect.bisect_right(sb, x) / len(sb)))
    return gap


def _level(value: float, moderate: float, significant: float, higher_is_worse: bool = True) -> str:
    if higher_is_worse:
        return "significant" if value >= significant else "moderate" if value >= moderate else "stable"
    return "significant" if value < significant else "moderate" if value < moderate else "stable"


def _rate(rows: list[ChatMetric], attr: str) -> float | None:
    return sum(bool(getattr(r, attr)) for r in rows) / len(rows) if rows else None


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


async def _content_drift(session: AsyncSession, workspace_id: UUID, split: datetime) -> dict[str, Any]:
    model = get_embedding_provider().model_name
    base = (
        select(DocumentChunk.embedding_vector)
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(
            Document.workspace_id == workspace_id,
            DocumentChunk.embedding_model == model,
            DocumentChunk.embedding_vector.is_not(None),
        )
    )
    recent_q = base.where(DocumentChunk.created_at >= split).subquery()
    older_q = base.where(DocumentChunk.created_at < split).subquery()
    counts = (
        await session.execute(
            select(
                select(func.count()).select_from(recent_q).scalar_subquery(),
                select(func.count()).select_from(older_q).scalar_subquery(),
            )
        )
    ).one()
    recent_n, older_n = int(counts[0]), int(counts[1])
    result: dict[str, Any] = {"recent_chunks": recent_n, "baseline_chunks": older_n, "similarity": None, "level": "insufficient_data"}
    if recent_n < MIN_SAMPLES or older_n < MIN_SAMPLES:
        return result

    recent_centroid = select(func.avg(recent_q.c.embedding_vector)).scalar_subquery()
    older_centroid = select(func.avg(older_q.c.embedding_vector)).scalar_subquery()
    # pgvector's <=> is cosine distance; avg() over a vector column gives the centroid.
    distance = (
        await session.execute(select(recent_centroid.op("<=>", return_type=Float)(older_centroid)))
    ).scalar_one()
    similarity = 1.0 - float(distance)
    result.update(
        similarity=round(similarity, 4),
        level=_level(similarity, CONTENT_MODERATE, CONTENT_SIGNIFICANT, higher_is_worse=False),
    )
    return result


async def workspace_quality(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    days: int = 30,
    recent_days: int = 7,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    start = now - timedelta(days=days)
    split = now - timedelta(days=recent_days)
    rows = list(
        (
            await session.execute(
                select(ChatMetric)
                .where(ChatMetric.workspace_id == workspace_id, ChatMetric.created_at >= start)
                .order_by(ChatMetric.created_at)
                .limit(MAX_ROWS)
            )
        ).scalars()
    )
    ok = [r for r in rows if r.status == "ok"]
    rated = [r for r in ok if r.feedback]
    latencies = [r.total_ms for r in ok]

    summary = {
        "questions": len(rows),
        "errors": len(rows) - len(ok),
        "error_rate": (len(rows) - len(ok)) / len(rows) if rows else None,
        "latency_p50_ms": percentile(latencies, 50),
        "latency_p95_ms": percentile(latencies, 95),
        "retrieval_p95_ms": percentile([r.retrieval_ms for r in ok if r.retrieval_ms is not None], 95),
        "generation_p95_ms": percentile([r.generation_ms for r in ok if r.generation_ms is not None], 95),
        "answered_from_documents_rate": _rate(ok, "used_context"),
        "declined_rate": _rate(ok, "declined"),
        "gated_rate": _rate(ok, "gated"),
        "follow_up_rate": _rate(ok, "follow_up_rewritten"),
        "mean_best_similarity": _mean([r.best_similarity for r in ok if r.best_similarity is not None]),
        "feedback_up": sum(r.feedback == 1 for r in rated),
        "feedback_down": sum(r.feedback == -1 for r in rated),
        "satisfaction": sum(r.feedback == 1 for r in rated) / len(rated) if rated else None,
    }

    by_day: dict[str, list[ChatMetric]] = defaultdict(list)
    for r in rows:
        by_day[r.created_at.astimezone(UTC).date().isoformat()].append(r)
    daily = []
    for offset in range(days - 1, -1, -1):
        day = (now - timedelta(days=offset)).date().isoformat()
        day_rows = by_day.get(day, [])
        day_ok = [r for r in day_rows if r.status == "ok"]
        daily.append(
            {
                "date": day,
                "questions": len(day_rows),
                "errors": len(day_rows) - len(day_ok),
                "latency_p95_ms": percentile([r.total_ms for r in day_ok], 95),
                "declined_rate": _rate(day_ok, "declined"),
                "mean_best_similarity": _mean([r.best_similarity for r in day_ok if r.best_similarity is not None]),
                "feedback_up": sum(r.feedback == 1 for r in day_ok),
                "feedback_down": sum(r.feedback == -1 for r in day_ok),
            }
        )

    baseline = [r for r in ok if r.created_at < split]
    recent = [r for r in ok if r.created_at >= split]
    base_sim = [r.best_similarity for r in baseline if r.best_similarity is not None]
    recent_sim = [r.best_similarity for r in recent if r.best_similarity is not None]

    question_drift: dict[str, Any] = {
        "baseline_samples": len(base_sim),
        "recent_samples": len(recent_sim),
        "psi": None,
        "ks": None,
        "baseline_mean": _mean(base_sim),
        "recent_mean": _mean(recent_sim),
        "level": "insufficient_data",
    }
    if len(base_sim) >= MIN_SAMPLES and len(recent_sim) >= MIN_SAMPLES:
        psi = population_stability_index(base_sim, recent_sim)
        question_drift.update(
            psi=round(psi, 4),
            ks=round(ks_statistic(base_sim, recent_sim), 4),
            level=_level(psi, PSI_MODERATE, PSI_SIGNIFICANT),
        )

    decline_shift: dict[str, Any] = {
        "baseline_rate": _rate(baseline, "declined"),
        "recent_rate": _rate(recent, "declined"),
        "change_points": None,
        "level": "insufficient_data",
    }
    if len(baseline) >= MIN_SAMPLES and len(recent) >= MIN_SAMPLES:
        change = 100 * (decline_shift["recent_rate"] - decline_shift["baseline_rate"])
        decline_shift.update(
            change_points=round(change, 1),
            level=_level(abs(change), DECLINE_MODERATE, DECLINE_SIGNIFICANT),
        )

    return {
        "window_days": days,
        "recent_days": recent_days,
        "generated_at": now.isoformat(timespec="seconds"),
        "summary": summary,
        "daily": daily,
        "drift": {
            "question_similarity": question_drift,
            "decline_rate": decline_shift,
            "content": await _content_drift(session, workspace_id, split),
        },
    }
