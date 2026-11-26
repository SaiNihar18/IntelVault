"""In-memory sliding-window rate limiting, exposed as FastAPI dependencies.

State lives in the process, which fits a single-instance deployment (Render
free tier). Running several instances would need a shared store such as
Postgres or Redis behind the same interface.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable

from fastapi import Depends, Request

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.errors import RateLimitExceededError
from app.models.user import User

WINDOW_SECONDS = 60.0
_PRUNE_EVERY = 1000


class SlidingWindowLimiter:
    def __init__(self, window_seconds: float = WINDOW_SECONDS) -> None:
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._calls = 0

    def hit(self, key: str, limit: int, now: float | None = None) -> int | None:
        """Record a request. Returns None if allowed, else seconds until a slot frees up."""
        now = time.monotonic() if now is None else now
        cutoff = now - self.window
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= cutoff:
            hits.popleft()

        self._calls += 1
        if self._calls % _PRUNE_EVERY == 0:
            self._prune(cutoff)

        if len(hits) >= limit:
            return max(1, math.ceil(hits[0] + self.window - now))
        hits.append(now)
        return None

    def _prune(self, cutoff: float) -> None:
        for key in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
            del self._hits[key]

    def reset(self) -> None:
        self._hits.clear()


limiter = SlidingWindowLimiter()


def client_ip(request: Request) -> str:
    """Best-effort client IP behind ``TRUSTED_PROXY_HOPS`` reverse proxies.

    Each trusted proxy appends the address it saw to X-Forwarded-For, so the
    client is the Nth entry from the right. Entries further left are
    client-controlled and could be spoofed, so they are ignored.
    """
    hops = settings.TRUSTED_PROXY_HOPS
    forwarded = request.headers.get("x-forwarded-for")
    if hops > 0 and forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-min(hops, len(parts))]
    return request.client.host if request.client else "unknown"


def _check(bucket: str, identity: str, limit_setting: str) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return
    limit = int(getattr(settings, limit_setting))
    retry_after = limiter.hit(f"{bucket}:{identity}", limit)
    if retry_after is not None:
        raise RateLimitExceededError(retry_after)


def rate_limit_by_ip(bucket: str, limit_setting: str) -> Callable[..., None]:
    async def dependency(request: Request) -> None:
        _check(bucket, client_ip(request), limit_setting)

    return dependency


def rate_limit_by_user(bucket: str, limit_setting: str) -> Callable[..., None]:
    async def dependency(current_user: User = Depends(get_current_user)) -> None:
        _check(bucket, str(current_user.id), limit_setting)

    return dependency


auth_rate_limit = rate_limit_by_ip("auth", "RATE_LIMIT_AUTH_PER_MINUTE")
public_share_rate_limit = rate_limit_by_ip("share", "RATE_LIMIT_PUBLIC_SHARE_PER_MINUTE")
chat_rate_limit = rate_limit_by_user("chat", "RATE_LIMIT_CHAT_PER_MINUTE")
upload_rate_limit = rate_limit_by_user("upload", "RATE_LIMIT_UPLOAD_PER_MINUTE")
