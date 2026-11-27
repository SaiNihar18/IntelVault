"""Ranking and separation metrics. Pure functions over relevance lists, so they are unit-testable."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def hit_at_k(relevances: Sequence[bool], k: int) -> float:
    """1.0 if any of the top-k results is relevant (the answer is reachable), else 0.0."""
    return 1.0 if any(relevances[:k]) else 0.0


def reciprocal_rank(relevances: Sequence[bool], k: int = 10) -> float:
    """1 / rank of the first relevant result within the top k, else 0."""
    for rank, relevant in enumerate(relevances[:k], start=1):
        if relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(relevances: Sequence[bool], k: int, total_relevant: int) -> float:
    """Binary-relevance nDCG@k.

    ``total_relevant`` is the number of relevant chunks in the whole index (a
    fact can appear in two overlapping chunks), used to build the ideal ranking.
    """
    if total_relevant <= 0:
        return 0.0
    gains = np.asarray(relevances[:k], dtype=float)
    discounts = 1.0 / np.log2(np.arange(2, gains.size + 2))
    dcg = float(np.sum(gains * discounts))
    ideal_hits = min(total_relevant, k)
    idcg = float(np.sum(1.0 / np.log2(np.arange(2, ideal_hits + 2))))
    return dcg / idcg


def auroc(positive_scores: Sequence[float], negative_scores: Sequence[float]) -> float | None:
    """Probability that a random positive scores higher than a random negative (ties count half).

    Used to ask: does the top retrieval score separate answerable questions
    (positives) from out-of-scope ones (negatives)? 0.5 = no signal, 1.0 = perfect.
    """
    pos = np.asarray(positive_scores, dtype=float)
    neg = np.asarray(negative_scores, dtype=float)
    if pos.size == 0 or neg.size == 0:
        return None
    greater = (pos[:, None] > neg[None, :]).sum()
    ties = (pos[:, None] == neg[None, :]).sum()
    return float((greater + 0.5 * ties) / (pos.size * neg.size))


def best_threshold(positive_scores: Sequence[float], negative_scores: Sequence[float]) -> tuple[float, float]:
    """Score cut-off that maximises balanced accuracy (Youden's J) between the two groups.

    Returns (threshold, balanced_accuracy). Scores >= threshold are treated as answerable.
    """
    pos = np.asarray(positive_scores, dtype=float)
    neg = np.asarray(negative_scores, dtype=float)
    candidates = np.unique(np.concatenate([pos, neg]))
    best = (float(candidates[0]) if candidates.size else 0.0, 0.5)
    for t in candidates:
        tpr = float((pos >= t).mean()) if pos.size else 0.0
        tnr = float((neg < t).mean()) if neg.size else 0.0
        balanced = (tpr + tnr) / 2
        if balanced > best[1]:
            best = (float(t), balanced)
    return best


def percentile(values: Sequence[float], q: float) -> float:
    return float(np.percentile(np.asarray(values, dtype=float), q)) if len(values) else 0.0
