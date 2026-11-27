import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve `backend/.env` regardless of process cwd (fixes uvicorn --reload workers on Windows).
_BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent

# INTELVAULT_ENV_FILE lets tests and containers point at a different env file;
# setting it to an empty string disables .env loading entirely.
_ENV_FILE = os.environ.get("INTELVAULT_ENV_FILE", str(_BACKEND_ROOT / ".env")) or None

# Vector size of document_chunks.embedding_vector. It is part of the database
# schema (pgvector columns and HNSW indexes need a fixed size), so it is a
# constant rather than a setting; changing it needs a migration and a reindex.
EMBEDDING_DIMENSION = 768


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "IntelVault"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"

    API_V1_PREFIX: str = "/api/v1"

    DATABASE_URL: str = Field(
        ...,
        description="Async SQLAlchemy URL, e.g. postgresql+asyncpg://user:pass@host/db",
    )

    CORS_ORIGINS: str | list[str] = Field(default_factory=lambda: ["http://localhost:3000", "http://localhost:5173"])

    JWT_SECRET: str = Field(
        ...,
        min_length=32,
        description="HS256 signing secret; use a long random value in production.",
    )
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    BCRYPT_ROUNDS: int = 12
    FILE_STORAGE_ROOT: str = str(_BACKEND_ROOT / "storage")
    CHUNK_SIZE_CHARS: int = 1200
    CHUNK_OVERLAP_CHARS: int = 200
    # "structured" splits on headings, paragraphs and sentences and prefixes each
    # chunk with its section path; "fixed" is plain fixed-size character windows.
    CHUNK_STRATEGY: Literal["structured", "fixed"] = "structured"
    # "auto" uses Gemini when GEMINI_API_KEY is set, else hash vectors (dev only).
    # "local" runs BAAI/bge-base-en-v1.5 on CPU via fastembed (requirements-local.txt).
    EMBEDDING_PROVIDER: Literal["auto", "gemini", "local", "deterministic"] = "auto"
    LOCAL_EMBEDDING_MODEL: str = "BAAI/bge-base-en-v1.5"
    EMBEDDING_CACHE_DIR: str | None = None
    ENABLE_OCR: bool = False
    OCR_MIN_PAGE_TEXT_CHARS: int = 40
    OCR_LANG: str = "eng"
    TESSERACT_CMD: str | None = None
    LLM_PROVIDER: str = "deterministic"
    GEMINI_API_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta"
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-3.5-flash"
    GEMINI_MAX_RETRIES: int = 3
    GEMINI_RETRY_BASE_DELAY_SECONDS: float = 1.0
    GEMINI_REQUEST_TIMEOUT_SECONDS: float = 60.0
    GROQ_API_KEY: str | None = None
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    GROQ_API_BASE_URL: str = "https://api.groq.com/openai/v1"
    GROQ_MAX_RETRIES: int = 3
    GROQ_RETRY_BASE_DELAY_SECONDS: float = 1.0
    GROQ_REQUEST_TIMEOUT_SECONDS: float = 60.0
    # Small, fast model used to rewrite follow-up questions into standalone ones.
    GROQ_CONDENSE_MODEL: str = "llama-3.1-8b-instant"
    # Previous messages of the session given to the model as conversation context.
    CHAT_HISTORY_MESSAGES: int = 6
    # If the best cosine similarity between the question and any retrieved passage
    # is below this, no passages are sent: the question is treated as unrelated to
    # the documents. Calibrated in eval/RESULTS.md (no answerable question scored lower).
    ANSWERABILITY_MIN_SIMILARITY: float = 0.60
    PUBLIC_API_BASE_URL: str = "http://127.0.0.1:8000"
    RETRIEVAL_TOP_K: int = 5
    # hybrid = vector + full-text search merged with Reciprocal Rank Fusion
    RETRIEVAL_MODE: Literal["hybrid", "vector", "keyword"] = "hybrid"
    RETRIEVAL_CANDIDATES: int = 30
    RETRIEVAL_RRF_K: int = 60
    # Weight of the full-text ranking relative to the vector ranking in the fusion.
    # 0.5 measured best in eval/RESULTS.md: full-text search is weak on paraphrased
    # questions but still wins exact names and numbers.
    RETRIEVAL_KEYWORD_WEIGHT: float = 0.5
    COHERE_API_KEY: str | None = None
    COHERE_RERANK_MODEL: str = "rerank-english-v3.0"

    # Uploads
    MAX_UPLOAD_SIZE_MB: int = 25

    # In-memory rate limiting (per process). Limits are requests per minute.
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_AUTH_PER_MINUTE: int = 10
    RATE_LIMIT_CHAT_PER_MINUTE: int = 20
    RATE_LIMIT_UPLOAD_PER_MINUTE: int = 20
    RATE_LIMIT_PUBLIC_SHARE_PER_MINUTE: int = 30
    # Number of reverse proxies in front of the API that append to X-Forwarded-For.
    # 0 = use the socket peer address directly (local development).
    TRUSTED_PROXY_HOPS: int = 1

    # A document stuck in "processing" longer than this can be re-queued
    # (background work is lost if the server restarts mid-processing).
    PROCESSING_STALE_AFTER_MINUTES: int = 10

    # Supabase Storage (optional – leave blank for local filesystem fallback)
    SUPABASE_URL: str | None = None
    SUPABASE_SERVICE_KEY: str | None = None
    SUPABASE_BUCKET: str = "documents"

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> list[str]:
        if v is None or v == "":
            return ["http://localhost:3000", "http://localhost:5173"]
        if isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()]
        if isinstance(v, str):
            s = v.strip()
            if s.startswith("["):
                try:
                    parsed = json.loads(s)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, list):
                    return [str(x).strip() for x in parsed if str(x).strip()]
            return [part.strip() for part in v.split(",") if part.strip()]
        raise TypeError("CORS_ORIGINS must be a comma-separated string or a list")

    @field_validator("BCRYPT_ROUNDS")
    @classmethod
    def validate_bcrypt_rounds(cls, v: int) -> int:
        if v < 4 or v > 31:
            raise ValueError("BCRYPT_ROUNDS must be between 4 and 31")
        return v

    @field_validator("CHUNK_SIZE_CHARS")
    @classmethod
    def validate_chunk_size(cls, v: int) -> int:
        if v < 200:
            raise ValueError("CHUNK_SIZE_CHARS must be >= 200")
        return v

    @field_validator("CHUNK_OVERLAP_CHARS")
    @classmethod
    def validate_chunk_overlap(cls, v: int) -> int:
        if v < 0:
            raise ValueError("CHUNK_OVERLAP_CHARS must be >= 0")
        return v

    @field_validator("OCR_MIN_PAGE_TEXT_CHARS")
    @classmethod
    def validate_ocr_min_page_text_chars(cls, v: int) -> int:
        if v < 0:
            raise ValueError("OCR_MIN_PAGE_TEXT_CHARS must be >= 0")
        return v

    @field_validator("GEMINI_MAX_RETRIES")
    @classmethod
    def validate_gemini_max_retries(cls, v: int) -> int:
        if v < 0 or v > 10:
            raise ValueError("GEMINI_MAX_RETRIES must be between 0 and 10")
        return v

    @field_validator("GEMINI_RETRY_BASE_DELAY_SECONDS")
    @classmethod
    def validate_gemini_retry_base_delay_seconds(cls, v: float) -> float:
        if v < 0:
            raise ValueError("GEMINI_RETRY_BASE_DELAY_SECONDS must be >= 0")
        return v

    @field_validator("GEMINI_REQUEST_TIMEOUT_SECONDS")
    @classmethod
    def validate_gemini_request_timeout_seconds(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("GEMINI_REQUEST_TIMEOUT_SECONDS must be > 0")
        return v

    @field_validator("GROQ_MAX_RETRIES")
    @classmethod
    def validate_groq_max_retries(cls, v: int) -> int:
        if v < 0 or v > 10:
            raise ValueError("GROQ_MAX_RETRIES must be between 0 and 10")
        return v

    @field_validator("GROQ_RETRY_BASE_DELAY_SECONDS")
    @classmethod
    def validate_groq_retry_base_delay_seconds(cls, v: float) -> float:
        if v < 0:
            raise ValueError("GROQ_RETRY_BASE_DELAY_SECONDS must be >= 0")
        return v

    @field_validator("GROQ_REQUEST_TIMEOUT_SECONDS")
    @classmethod
    def validate_groq_request_timeout_seconds(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("GROQ_REQUEST_TIMEOUT_SECONDS must be > 0")
        return v

    @field_validator("MAX_UPLOAD_SIZE_MB")
    @classmethod
    def validate_max_upload_size_mb(cls, v: int) -> int:
        if v < 1 or v > 200:
            raise ValueError("MAX_UPLOAD_SIZE_MB must be between 1 and 200")
        return v

    @field_validator("RETRIEVAL_CANDIDATES")
    @classmethod
    def validate_retrieval_candidates(cls, v: int) -> int:
        if v < 5 or v > 200:
            raise ValueError("RETRIEVAL_CANDIDATES must be between 5 and 200")
        return v

    @field_validator("RETRIEVAL_KEYWORD_WEIGHT")
    @classmethod
    def validate_retrieval_keyword_weight(cls, v: float) -> float:
        if v < 0 or v > 2:
            raise ValueError("RETRIEVAL_KEYWORD_WEIGHT must be between 0 and 2")
        return v

    @field_validator("RETRIEVAL_TOP_K")
    @classmethod
    def validate_retrieval_top_k(cls, v: int) -> int:
        if v < 1 or v > 20:
            raise ValueError("RETRIEVAL_TOP_K must be between 1 and 20")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
