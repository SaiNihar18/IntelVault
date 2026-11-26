from __future__ import annotations

import hashlib
import logging
from abc import ABC, abstractmethod

from app.core.config import settings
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


def get_embedding_provider() -> EmbeddingProvider:
    if settings.GEMINI_API_KEY:
        return GeminiEmbeddingProvider(
            api_key=settings.GEMINI_API_KEY,
            base_url=settings.GEMINI_API_BASE_URL,
            dimension=settings.EMBEDDING_DIMENSION,
        )
    return DeterministicEmbeddingProvider(dimension=settings.EMBEDDING_DIMENSION)
