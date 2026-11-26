"""Shared async HTTP client for calls to external AI providers.

Every provider call (Gemini, Groq, Cohere) goes through ``request_json`` so
retry, backoff and error handling live in one place and never block the event
loop.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
MAX_RETRY_AFTER_SECONDS = 30.0

_client: httpx.AsyncClient | None = None
_client_loop: asyncio.AbstractEventLoop | None = None
_transport: httpx.AsyncBaseTransport | None = None


class UpstreamError(Exception):
    """Raised when an upstream call fails permanently or exhausts its retries."""

    def __init__(self, service: str, message: str, status_code: int | None = None) -> None:
        self.service = service
        self.status_code = status_code
        super().__init__(f"{service}: {message}")


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Swap the transport (tests use ``httpx.MockTransport``)."""
    global _transport, _client, _client_loop
    _transport = transport
    _client = None
    _client_loop = None


def get_client() -> httpx.AsyncClient:
    """Return a pooled client bound to the running event loop."""
    global _client, _client_loop
    loop = asyncio.get_running_loop()
    if _client is None or _client.is_closed or _client_loop is not loop:
        _client = httpx.AsyncClient(
            transport=_transport,
            # Some provider edges (Cloudflare) reject default library user agents.
            headers={"User-Agent": "IntelVault/1.0"},
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        _client_loop = loop
    return _client


async def close_client() -> None:
    global _client, _client_loop
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None
    _client_loop = None


def _retry_after_seconds(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if not value:
        return None
    try:
        return min(MAX_RETRY_AFTER_SECONDS, max(0.0, float(value)))
    except ValueError:
        return None


async def request_json(
    method: str,
    url: str,
    *,
    service: str,
    json: Any = None,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_retries: int = 3,
    base_delay: float = 1.0,
) -> Any:
    """Send a JSON request with exponential backoff on transient failures.

    Retries on 408/429/5xx and network errors, honouring ``Retry-After``.
    Raises ``UpstreamError`` on a non-retryable status or once retries run out.
    """
    attempts = max(1, max_retries + 1)
    client = get_client()

    for attempt in range(attempts):
        is_last = attempt == attempts - 1
        delay = base_delay * (2**attempt)
        try:
            response = await client.request(
                method, url, json=json, headers=headers, params=params, timeout=timeout
            )
        except httpx.TransportError as exc:
            if is_last:
                raise UpstreamError(service, f"network error: {type(exc).__name__}") from exc
            logger.warning(
                "upstream_network_error_retrying",
                extra={"service": service, "attempt": attempt + 1, "error": type(exc).__name__},
            )
            await asyncio.sleep(delay)
            continue

        if response.is_success:
            try:
                return response.json()
            except ValueError as exc:
                raise UpstreamError(service, "invalid JSON response", response.status_code) from exc

        if response.status_code not in RETRYABLE_STATUS_CODES or is_last:
            raise UpstreamError(service, f"HTTP {response.status_code}", response.status_code)

        retry_after = _retry_after_seconds(response)
        logger.warning(
            "upstream_http_error_retrying",
            extra={"service": service, "attempt": attempt + 1, "status": response.status_code},
        )
        await asyncio.sleep(retry_after if retry_after is not None else delay)

    raise UpstreamError(service, "retries exhausted")  # pragma: no cover - loop always returns/raises
