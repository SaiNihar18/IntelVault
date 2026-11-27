from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
from abc import ABC, abstractmethod
from typing import Any

from app.core.config import EMBEDDING_DIMENSION, settings
from app.core.errors import EmbeddingServiceError
from app.core.http import UpstreamError, request_json

logger = logging.getLogger(__name__)

GEMINI_EMBEDDING_MODEL = "gemini-embedding-2"
GEMINI_BATCH_SIZE = 50


class EmbeddingProvider(ABC):
    """Turns text into vectors. Every vector in one index must come from the same provider."""

    model_name: str

    @abstractmethod
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class DeterministicEmbeddingProvider(EmbeddingProvider):
    """Hash-based vectors for offline development and tests only.

    These carry no semantic meaning, so retrieval quality is effectively
    random. They are never used as a fallback for a real provider.
    """

    model_name = "deterministic-hash"

    def __init__(self, dimension: int) -> None:
        self.dimension = dimension

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def _embed_one(self, text: str) -> list[float]:
        seed = hashlib.sha256(text.encode("utf-8")).digest()
        buf = bytearray(seed)
        while len(buf) < self.dimension * 2:
            buf.extend(hashlib.sha256(bytes(buf)).digest())

        out: list[float] = []
        for i in range(self.dimension):
            raw = int.from_bytes(buf[i * 2 : i * 2 + 2], byteorder="big", signed=False)
            out.append((raw / 32767.5) - 1.0)
        return out


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Semantic embeddings from the Gemini API.

    Failures raise ``EmbeddingServiceError`` instead of silently substituting
    other vectors, because mixing vector spaces corrupts the index.
    """

    model_name = GEMINI_EMBEDDING_MODEL

    def __init__(self, api_key: str, base_url: str, dimension: int) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.dimension = dimension

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        for start in range(0, len(texts), GEMINI_BATCH_SIZE):
            out.extend(await self._embed_batch(texts[start : start + GEMINI_BATCH_SIZE]))
        return out

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        model_path = f"models/{self.model_name}"
        payload = {
            "requests": [
                {
                    "model": model_path,
                    "content": {"parts": [{"text": text}]},
                    "outputDimensionality": self.dimension,
                }
                for text in batch
            ]
        }
        try:
            body = await request_json(
                "POST",
                f"{self.base_url}/{model_path}:batchEmbedContents",
                service="gemini-embeddings",
                json=payload,
                headers={"x-goog-api-key": self.api_key},
                timeout=settings.GEMINI_REQUEST_TIMEOUT_SECONDS,
                max_retries=settings.GEMINI_MAX_RETRIES,
                base_delay=settings.GEMINI_RETRY_BASE_DELAY_SECONDS,
            )
        except UpstreamError as exc:
            raise EmbeddingServiceError(str(exc)) from exc

        embeddings = body.get("embeddings") if isinstance(body, dict) else None
        if not isinstance(embeddings, list) or len(embeddings) != len(batch):
            raise EmbeddingServiceError(
                f"expected {len(batch)} embeddings, got {len(embeddings or [])}"
            )

        vectors: list[list[float]] = []
        for item in embeddings:
            values = item.get("values") if isinstance(item, dict) else None
            if not values or len(values) != self.dimension:
                raise EmbeddingServiceError(
                    f"embedding has wrong dimension (expected {self.dimension})"
                )
            vectors.append([float(v) for v in values])
        return vectors


class LocalEmbeddingProvider(EmbeddingProvider):
    """CPU embeddings with fastembed (ONNX), for on-prem or offline deployments.

    Requires ``pip install -r requirements-local.txt``. The model (about 210 MB
    for bge-base-en-v1.5) downloads once into EMBEDDING_CACHE_DIR. Inference
    runs in a worker thread so it never blocks the event loop.
    """

    _models: dict[str, Any] = {}
    _lock = threading.Lock()

    def __init__(self, model_name: str, dimension: int, cache_dir: str | None = None) -> None:
        self.model_name = model_name
        self.dimension = dimension
        self.cache_dir = cache_dir

    def _model(self) -> Any:
        with self._lock:
            if self.model_name not in self._models:
                try:
                    from fastembed import TextEmbedding
                except ImportError as exc:
                    raise EmbeddingServiceError(
                        "EMBEDDING_PROVIDER=local needs fastembed: pip install -r requirements-local.txt"
                    ) from exc
                self._models[self.model_name] = TextEmbedding(model_name=self.model_name, cache_dir=self.cache_dir)
            return self._models[self.model_name]

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        vectors = [[float(x) for x in vec] for vec in self._model().embed(texts)]
        if any(len(v) != self.dimension for v in vectors):
            raise EmbeddingServiceError(f"{self.model_name} does not produce {self.dimension}-dim vectors")
        return vectors

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return await asyncio.to_thread(self._embed_sync, texts)


def get_embedding_provider() -> EmbeddingProvider:
    choice = settings.EMBEDDING_PROVIDER
    if choice == "auto":
        choice = "gemini" if settings.GEMINI_API_KEY else "deterministic"
    if choice == "gemini":
        if not settings.GEMINI_API_KEY:
            raise EmbeddingServiceError("EMBEDDING_PROVIDER=gemini needs GEMINI_API_KEY")
        return GeminiEmbeddingProvider(
            api_key=settings.GEMINI_API_KEY,
            base_url=settings.GEMINI_API_BASE_URL,
            dimension=EMBEDDING_DIMENSION,
        )
    if choice == "local":
        return LocalEmbeddingProvider(settings.LOCAL_EMBEDDING_MODEL, EMBEDDING_DIMENSION, settings.EMBEDDING_CACHE_DIR)
    return DeterministicEmbeddingProvider(dimension=EMBEDDING_DIMENSION)
