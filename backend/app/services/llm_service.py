from __future__ import annotations

import re
from abc import ABC, abstractmethod

from app.core.config import settings
from app.core.errors import LLMServiceError
from app.core.http import UpstreamError, request_json


def _clean_llm_response(text: str) -> str:
    """Clean unwanted citation bracket artifacts and strange unicode spaces."""
    if not text:
        return ""
    # 1. Remove bracketed citation tags like 【...】
    text = re.sub(r"【[^】]*】", "", text)
    # 2. Remove inline filename/page bracket citations like [UBS_GTP_2027.pdf, p.2]
    text = re.sub(
        r"\[[a-zA-Z0-9_\-.\s]+\.(?:pdf|png|jpg|jpeg|webp|txt|md|csv|json)[^\]]*\]",
        "",
        text,
        flags=re.IGNORECASE,
    )
    # 3. Replace non-breaking / narrow spaces with standard spaces
    text = text.replace("\u202f", " ").replace("\u00a0", " ").replace("\u200b", "")
    # 4. Clean stray spaces before punctuation
    text = re.sub(r" +([.,!?:;])", r"\1", text)
    # 5. Collapse excessive horizontal spaces
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


class ChatCompletionProvider(ABC):
    @abstractmethod
    async def generate_answer(
        self,
        question: str,
        context_blocks: list[str],
        workspace_name: str = "Unknown",
        document_count: int = 0,
    ) -> str:
        raise NotImplementedError


class DeterministicChatProvider(ChatCompletionProvider):
    """Offline provider for local development and tests (LLM_PROVIDER=deterministic)."""

    async def generate_answer(
        self,
        question: str,
        context_blocks: list[str],
        workspace_name: str = "Unknown",
        document_count: int = 0,
    ) -> str:
        if not context_blocks:
            return "I could not find accessible document content relevant to that question. [NO_CONTEXT_USED]"

        excerpts = [block.strip() for block in context_blocks[:3] if block.strip()]
        body = " ".join(excerpts)[:1200]
        return _clean_llm_response("Based on the accessible documents, the most relevant information is: " + body)


def _build_context_prompt(
    question: str,
    context_blocks: list[str],
    workspace_name: str,
    document_count: int,
) -> str:
    system_prompt = (
        f"You are IntelVault AI, a helpful secure document assistant.\n"
        f"Role & Context: You are operating within the '{workspace_name}' workspace, which currently contains {document_count} documents. "
        "Maintain awareness of this environment and provide these details if asked.\n\n"
        "Guidelines:\n"
        "1. Greetings & Casual Interactions: Respond naturally and conversationally to greetings (e.g. 'Hey there', 'hello', 'hi') "
        "without generating citations or searching the document base. Append [NO_CONTEXT_USED] at the end of your response.\n"
        "2. General Queries: Answer broad, general knowledge questions using standard capabilities without forcing citations from the workspace documents. "
        "Append [NO_CONTEXT_USED] at the end of your response.\n"
        "3. Out-of-Context Queries: If a question requires specific knowledge that is not present in the provided document set (PDS) or context, "
        "do not attempt to guess or cite irrelevant information. Instead, respond formally: 'The requested information is not available within the current workspace documents.' "
        "Append [NO_CONTEXT_USED] at the end of your response.\n"
        "4. Context-Based Queries: If the answer is present in the context, answer using the context with clear explanations.\n"
        "5. Clean Markdown Formatting: Format your answer with clean, beautiful Markdown (e.g., bullet lists, bold text, headings). "
        "NEVER include bracketed inline citation markers like 【...】 or [Document.pdf, p.X] inside the response text body.\n"
    )

    trimmed_blocks = [block.strip()[:900] for block in context_blocks[:4] if block.strip()]
    if not trimmed_blocks:
        return (
            f"{system_prompt}\n"
            f"Question: {question}"
        )
    context_text = "\n\n".join(trimmed_blocks)
    return (
        f"{system_prompt}\n"
        f"Context:\n{context_text}\n\n"
        f"Question: {question}"
    )


async def _call_llm(
    *,
    service: str,
    url: str,
    payload: dict,
    headers: dict[str, str],
    timeout: float,
    max_retries: int,
    base_delay: float,
) -> dict:
    try:
        body = await request_json(
            "POST",
            url,
            service=service,
            json=payload,
            headers=headers,
            timeout=timeout,
            max_retries=max_retries,
            base_delay=base_delay,
        )
    except UpstreamError as exc:
        raise LLMServiceError(str(exc)) from exc
    if not isinstance(body, dict):
        raise LLMServiceError(f"{service}: unexpected response shape")
    return body


class GeminiChatProvider(ChatCompletionProvider):
    async def generate_answer(
        self,
        question: str,
        context_blocks: list[str],
        workspace_name: str = "Unknown",
        document_count: int = 0,
    ) -> str:
        if not settings.GEMINI_API_KEY:
            raise LLMServiceError("GEMINI_API_KEY is not configured")

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": _build_context_prompt(question, context_blocks, workspace_name, document_count)}
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.2},
        }
        body = await _call_llm(
            service="gemini-chat",
            url=f"{settings.GEMINI_API_BASE_URL.rstrip('/')}/models/{settings.GEMINI_MODEL}:generateContent",
            payload=payload,
            headers={"x-goog-api-key": settings.GEMINI_API_KEY},
            timeout=settings.GEMINI_REQUEST_TIMEOUT_SECONDS,
            max_retries=settings.GEMINI_MAX_RETRIES,
            base_delay=settings.GEMINI_RETRY_BASE_DELAY_SECONDS,
        )

        candidates = body.get("candidates") or []
        if not candidates:
            raise LLMServiceError("gemini-chat: response has no candidates")
        parts = candidates[0].get("content", {}).get("parts") or []
        content = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
        if not content:
            raise LLMServiceError("gemini-chat: response has no text")
        return _clean_llm_response(content)


class GroqChatProvider(ChatCompletionProvider):
    async def generate_answer(
        self,
        question: str,
        context_blocks: list[str],
        workspace_name: str = "Unknown",
        document_count: int = 0,
    ) -> str:
        if not settings.GROQ_API_KEY:
            raise LLMServiceError("GROQ_API_KEY is not configured")

        payload = {
            "model": settings.GROQ_MODEL,
            "messages": [
                {
                    "role": "user",
                    "content": _build_context_prompt(question, context_blocks, workspace_name, document_count),
                }
            ],
            "temperature": 0.2,
        }
        body = await _call_llm(
            service="groq-chat",
            url=f"{settings.GROQ_API_BASE_URL.rstrip('/')}/chat/completions",
            payload=payload,
            headers={"Authorization": f"Bearer {settings.GROQ_API_KEY}"},
            timeout=settings.GROQ_REQUEST_TIMEOUT_SECONDS,
            max_retries=settings.GROQ_MAX_RETRIES,
            base_delay=settings.GROQ_RETRY_BASE_DELAY_SECONDS,
        )

        choices = body.get("choices") or []
        if not choices:
            raise LLMServiceError("groq-chat: response has no choices")
        content = choices[0].get("message", {}).get("content")
        if not content:
            raise LLMServiceError("groq-chat: response has no content")
        return _clean_llm_response(str(content))


def get_chat_completion_provider() -> ChatCompletionProvider:
    provider = settings.LLM_PROVIDER.lower()
    if provider == "gemini" and settings.GEMINI_API_KEY:
        return GeminiChatProvider()
    elif provider == "groq" and settings.GROQ_API_KEY:
        return GroqChatProvider()
    return DeterministicChatProvider()
