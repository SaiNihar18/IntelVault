"""Retry policy and provider behaviour, with all HTTP mocked."""

import json

import httpx
import pytest

from app.core import http as http_module
from app.core.config import settings
from app.core.errors import EmbeddingServiceError, LLMServiceError
from app.core.http import UpstreamError, request_json
from app.services.embedding_service import GeminiEmbeddingProvider
from app.services.llm_service import (
    ChatTurn,
    GroqChatProvider,
    _clean_llm_response,
)


@pytest.fixture
def mock_http(monkeypatch):
    """Route all provider HTTP through a scripted handler; no real network."""
    calls: list[httpx.Request] = []
    responses: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    http_module.set_transport(httpx.MockTransport(handler))
    monkeypatch.setattr(settings, "GEMINI_RETRY_BASE_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(settings, "GROQ_RETRY_BASE_DELAY_SECONDS", 0.0)
    yield calls, responses
    http_module.set_transport(None)


async def test_retries_transient_errors_then_succeeds(mock_http):
    calls, responses = mock_http
    responses += [
        httpx.Response(503),
        httpx.ConnectError("boom"),
        httpx.Response(200, json={"ok": True}),
    ]
    body = await request_json("POST", "https://x.test", service="t", max_retries=3, base_delay=0)
    assert body == {"ok": True}
    assert len(calls) == 3


async def test_does_not_retry_client_errors(mock_http):
    calls, responses = mock_http
    responses.append(httpx.Response(400, json={"error": "bad"}))
    with pytest.raises(UpstreamError) as exc:
        await request_json("POST", "https://x.test", service="t", max_retries=3, base_delay=0)
    assert exc.value.status_code == 400
    assert len(calls) == 1


async def test_gives_up_after_max_retries(mock_http):
    calls, responses = mock_http
    responses += [httpx.Response(429, headers={"Retry-After": "0"})] * 3
    with pytest.raises(UpstreamError):
        await request_json("POST", "https://x.test", service="t", max_retries=2, base_delay=0)
    assert len(calls) == 3


def _gemini(dimension: int = 4) -> GeminiEmbeddingProvider:
    return GeminiEmbeddingProvider(api_key="test-key", base_url="https://gemini.test/v1beta", dimension=dimension)


async def test_gemini_embeddings_parse_and_keep_key_out_of_url(mock_http):
    calls, responses = mock_http
    responses.append(
        httpx.Response(200, json={"embeddings": [{"values": [0.1, 0.2, 0.3, 0.4]}, {"values": [1, 0, 0, 0]}]})
    )
    vectors = await _gemini().embed_texts(["a", "b"])
    assert vectors == [[0.1, 0.2, 0.3, 0.4], [1.0, 0.0, 0.0, 0.0]]
    request = calls[0]
    assert "key=" not in str(request.url)
    assert request.headers["x-goog-api-key"] == "test-key"
    assert json.loads(request.content)["requests"][0]["outputDimensionality"] == 4


async def test_gemini_failure_raises_instead_of_fake_vectors(mock_http):
    _, responses = mock_http
    responses += [httpx.Response(500)] * (settings.GEMINI_MAX_RETRIES + 1)
    with pytest.raises(EmbeddingServiceError):
        await _gemini().embed_texts(["a"])


async def test_gemini_wrong_dimension_is_rejected(mock_http):
    _, responses = mock_http
    responses.append(httpx.Response(200, json={"embeddings": [{"values": [0.1, 0.2]}]}))
    with pytest.raises(EmbeddingServiceError):
        await _gemini(dimension=4).embed_texts(["a"])


async def test_gemini_batches_large_inputs(mock_http):
    calls, responses = mock_http
    responses += [
        httpx.Response(200, json={"embeddings": [{"values": [1.0]}] * 50}),
        httpx.Response(200, json={"embeddings": [{"values": [1.0]}] * 10}),
    ]
    vectors = await _gemini(dimension=1).embed_texts(["t"] * 60)
    assert len(vectors) == 60
    assert len(calls) == 2


async def test_groq_structured_answer(mock_http, monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "groq-key")
    calls, responses = mock_http
    content = json.dumps({"answer": "Revenue grew 12% 【x】 [1].", "used_context": True, "citations": [1]})
    responses.append(httpx.Response(200, json={"choices": [{"message": {"content": content}}]}))
    answer = await GroqChatProvider().generate_answer("q", ["ctx"])
    assert answer.text == "Revenue grew 12% [1]."
    assert answer.used_context and answer.citations == [1]
    sent = json.loads(calls[0].content)
    assert sent["response_format"] == {"type": "json_object"}
    assert calls[0].headers["Authorization"] == "Bearer groq-key"


async def test_groq_falls_back_to_plain_text_when_json_mode_fails(mock_http, monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "groq-key")
    calls, responses = mock_http
    responses += [
        httpx.Response(400, json={"error": {"code": "json_validate_failed"}}),
        httpx.Response(200, json={"choices": [{"message": {"content": "Plain answer [2]."}}]}),
    ]
    answer = await GroqChatProvider().generate_answer("q", ["a", "b"])
    assert answer.text == "Plain answer [2]." and answer.citations == [2]
    assert "response_format" not in json.loads(calls[1].content)


async def test_condense_failure_keeps_original_question(mock_http, monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "groq-key")
    _, responses = mock_http
    responses += [httpx.Response(500)] * (settings.GROQ_MAX_RETRIES + 1)
    history = [ChatTurn("user", "Tell me about the Atlas X7"), ChatTurn("assistant", "It is a robot arm.")]
    assert await GroqChatProvider().condense_question(history, "What about its payload?") == "What about its payload?"


async def test_groq_outage_raises_service_error(mock_http, monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "groq-key")
    _, responses = mock_http
    responses += [httpx.Response(503)] * (settings.GROQ_MAX_RETRIES + 1)
    with pytest.raises(LLMServiceError) as exc:
        await GroqChatProvider().generate_answer("q", [])
    assert exc.value.status_code == 503
    assert "groq" not in exc.value.message.lower()  # provider details stay server-side


def test_clean_llm_response_strips_citation_artifacts():
    raw = "Answer [report.pdf, p.2] here now 【1†source】."
    assert _clean_llm_response(raw) == "Answer here now."
