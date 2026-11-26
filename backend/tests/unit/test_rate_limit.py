from starlette.requests import Request

from app.core import rate_limit
from app.core.rate_limit import SlidingWindowLimiter


def test_allows_up_to_limit_then_blocks():
    limiter = SlidingWindowLimiter(window_seconds=60)
    assert all(limiter.hit("k", limit=3, now=100.0 + i) is None for i in range(3))
    retry_after = limiter.hit("k", limit=3, now=103.0)
    # Oldest hit was at t=100, so a slot frees at t=160.
    assert retry_after == 57


def test_window_slides():
    limiter = SlidingWindowLimiter(window_seconds=60)
    limiter.hit("k", limit=1, now=0.0)
    assert limiter.hit("k", limit=1, now=30.0) is not None
    assert limiter.hit("k", limit=1, now=60.5) is None


def test_keys_are_independent():
    limiter = SlidingWindowLimiter(window_seconds=60)
    assert limiter.hit("a", limit=1, now=0.0) is None
    assert limiter.hit("b", limit=1, now=0.0) is None
    assert limiter.hit("a", limit=1, now=1.0) is not None


def _request(headers: dict[str, str], peer: str = "10.0.0.1") -> Request:
    return Request(
        {
            "type": "http",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
            "client": (peer, 1234),
        }
    )


def test_client_ip_uses_trusted_hop(monkeypatch):
    monkeypatch.setattr(rate_limit.settings, "TRUSTED_PROXY_HOPS", 1)
    req = _request({"X-Forwarded-For": "6.6.6.6, 203.0.113.9"})
    # The left entry is client-supplied (spoofable); the proxy-appended one wins.
    assert rate_limit.client_ip(req) == "203.0.113.9"


def test_client_ip_ignores_header_without_proxies(monkeypatch):
    monkeypatch.setattr(rate_limit.settings, "TRUSTED_PROXY_HOPS", 0)
    req = _request({"X-Forwarded-For": "6.6.6.6"}, peer="192.0.2.5")
    assert rate_limit.client_ip(req) == "192.0.2.5"
