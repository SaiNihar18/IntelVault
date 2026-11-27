"""Retrieval configurations compared by the ablation study.

Each config overrides application settings for one run. ``baseline`` mirrors
the current production settings; the others change exactly one thing, so any
difference in the metrics can be attributed to that change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class EvalConfig:
    name: str
    description: str
    overrides: dict[str, Any] = field(default_factory=dict)
    rerank: bool = False


_PRODUCTION = {
    "CHUNK_SIZE_CHARS": 1200,
    "CHUNK_OVERLAP_CHARS": 200,
    "CHUNK_STRATEGY": "structured",
    "RETRIEVAL_MODE": "hybrid",
    "RETRIEVAL_KEYWORD_WEIGHT": 0.5,
}


def _with(**changes: Any) -> dict[str, Any]:
    return {**_PRODUCTION, **changes}


CONFIGS: dict[str, EvalConfig] = {
    c.name: c
    for c in [
        EvalConfig(
            "baseline",
            "Production: structured chunks, pgvector + full-text (weight 0.5) fused with RRF, Cohere rerank",
            _with(),
            rerank=True,
        ),
        EvalConfig("no_rerank", "Baseline without the Cohere rerank pass", _with()),
        EvalConfig(
            "equal_weight_rrf",
            "No rerank, keyword and vector rankings weighted equally (1.0) in the fusion",
            _with(RETRIEVAL_KEYWORD_WEIGHT=1.0),
        ),
        EvalConfig("vector_only", "No rerank, pgvector similarity only", _with(RETRIEVAL_MODE="vector")),
        EvalConfig("keyword_only", "No rerank, Postgres full-text search only", _with(RETRIEVAL_MODE="keyword")),
        EvalConfig("fixed_chunks", "No rerank, fixed 1200-char windows instead of structured chunks", _with(CHUNK_STRATEGY="fixed")),
    ]
}
