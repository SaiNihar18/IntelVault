"""SQLite-backed cache for embeddings, reranks and LLM calls.

The first evaluation run calls the real APIs; later runs (and other configs
that share a chunking/embedding setup) are served from disk, so iterating on
the harness costs no free-tier quota.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def digest(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class DiskCache:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS kv (ns TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,"
            " PRIMARY KEY (ns, key))"
        )
        self._db.commit()

    def get(self, ns: str, key: str) -> Any | None:
        row = self._db.execute("SELECT value FROM kv WHERE ns = ? AND key = ?", (ns, key)).fetchone()
        return json.loads(row[0]) if row else None

    def set(self, ns: str, key: str, value: Any) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO kv (ns, key, value) VALUES (?, ?, ?)",
            (ns, key, json.dumps(value, ensure_ascii=False)),
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()


@dataclass
class CallStats:
    hits: int = 0
    misses: int = 0


class Throttle:
    """Enforce a minimum interval between uncached calls to respect free-tier rate limits."""

    def __init__(self, min_interval_seconds: float) -> None:
        self.min_interval = min_interval_seconds
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            delay = self._last + self.min_interval - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


class CachingEmbeddingProvider:
    """Wraps a real EmbeddingProvider; vectors are cached per (model, dimension, text).

    Uncached texts are sent in small batches. Free-tier quotas are per minute
    and count every text in a batch, so on failure it waits out the quota
    window before retrying.
    """

    BATCH_SIZE = 20
    QUOTA_WAIT_SECONDS = 65.0
    MAX_QUOTA_RETRIES = 3

    def __init__(self, inner: Any, cache: DiskCache, stats: CallStats) -> None:
        self.inner = inner
        self.cache = cache
        self.stats = stats
        self.model_name = inner.model_name
        self.dimension = getattr(inner, "dimension", None)

    async def _embed_with_quota_retry(self, batch: list[str]) -> list[list[float]]:
        from app.core.errors import EmbeddingServiceError

        for attempt in range(self.MAX_QUOTA_RETRIES + 1):
            try:
                return await self.inner.embed_texts(batch)
            except EmbeddingServiceError as exc:
                if attempt == self.MAX_QUOTA_RETRIES:
                    raise
                print(f"  embedding call failed ({exc.detail}); waiting {self.QUOTA_WAIT_SECONDS:.0f}s for quota", flush=True)
                await asyncio.sleep(self.QUOTA_WAIT_SECONDS)
        raise AssertionError("unreachable")

    def _key(self, text: str) -> str:
        return digest(self.model_name, self.dimension, text)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        results: list[list[float] | None] = [self.cache.get("embedding", self._key(t)) for t in texts]
        missing = [i for i, vec in enumerate(results) if vec is None]
        self.stats.hits += len(texts) - len(missing)
        if missing:
            self.stats.misses += len(missing)
            for start in range(0, len(missing), self.BATCH_SIZE):
                indices = missing[start : start + self.BATCH_SIZE]
                fresh = await self._embed_with_quota_retry([texts[i] for i in indices])
                for i, vec in zip(indices, fresh, strict=True):
                    self.cache.set("embedding", self._key(texts[i]), vec)
                    results[i] = vec
        return [vec for vec in results if vec is not None]


class CachingChatProvider:
    """Wraps a ChatCompletionProvider; answers are cached per full prompt input."""

    def __init__(self, inner: Any, cache: DiskCache, stats: CallStats, throttle: Throttle, model: str) -> None:
        self.inner = inner
        self.cache = cache
        self.stats = stats
        self.throttle = throttle
        self.model = model
        self.model_name = model
        # The context actually sent to the LLM, so the judge grades against the same evidence.
        self.last_context: list[str] = []

    async def generate_answer(
        self,
        question: str,
        passages: list[str],
        workspace_name: str = "Unknown",
        document_count: int = 0,
        history: list | None = None,
    ) -> Any:
        from app.services.llm_service import GeneratedAnswer

        self.last_context = list(passages)
        history_key = [(t.role, t.content) for t in history or []]
        # Workspace name differs per config run; it is not part of the content being judged.
        key = digest("v2", self.model, question, passages, document_count, history_key)
        cached = self.cache.get("answer", key)
        if cached is not None:
            self.stats.hits += 1
            return GeneratedAnswer(**cached)
        self.stats.misses += 1
        await self.throttle.wait()
        answer = await self.inner.generate_answer(question, passages, workspace_name, document_count, history)
        self.cache.set(
            "answer", key, {"text": answer.text, "used_context": answer.used_context, "citations": answer.citations}
        )
        return answer

    async def condense_question(self, history: list, question: str) -> str:
        return await self.inner.condense_question(history, question)
