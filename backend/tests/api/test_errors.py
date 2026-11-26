import httpx

from app.main import create_app


def _app_with_failing_route():
    app = create_app()

    @app.get("/boom")
    async def boom():
        raise RuntimeError("database password is hunter2")

    return app


def _client(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def test_unhandled_error_hides_internals():
    async with _client(_app_with_failing_route()) as c:
        res = await c.get("/boom", headers={"Origin": "http://frontend.test"})
    assert res.status_code == 500
    body = res.json()
    assert body["detail"] == "Internal server error"
    assert "traceback" not in body
    assert "hunter2" not in res.text
    assert body["request_id"] == res.headers["x-request-id"]
    # CORS headers are present so the browser can read the error.
    assert res.headers["access-control-allow-origin"] == "http://frontend.test"


async def test_request_id_is_echoed_or_generated():
    async with _client(create_app()) as c:
        echoed = await c.get("/api/v1/health", headers={"X-Request-ID": "abc-123"})
        generated = await c.get("/api/v1/health", headers={"X-Request-ID": "bad id with spaces"})
    assert echoed.headers["x-request-id"] == "abc-123"
    assert generated.headers["x-request-id"] != "bad id with spaces"
    assert len(generated.headers["x-request-id"]) == 32
