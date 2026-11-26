from app.core.config import settings
from tests.conftest import PASSWORD, register, unique_email


async def test_register_login_me(client):
    user = await register(client)
    me = await client.get("/auth/me", headers=user["headers"])
    assert me.status_code == 200
    assert me.json()["email"] == user["email"]

    login = await client.post("/auth/login", json={"email": user["email"], "password": PASSWORD})
    assert login.status_code == 200


async def test_wrong_password_rejected(client):
    user = await register(client)
    res = await client.post("/auth/login", json={"email": user["email"], "password": "wrong-password"})
    assert res.status_code == 401


async def test_duplicate_email_rejected(client):
    user = await register(client)
    res = await client.post("/auth/register", json={"email": user["email"], "password": PASSWORD})
    assert res.status_code == 409


async def test_short_password_returns_validation_list(client):
    res = await client.post("/auth/register", json={"email": unique_email(), "password": "short"})
    assert res.status_code == 422
    assert isinstance(res.json()["detail"], list)


async def test_refresh_token_rotation_revokes_old_token(client):
    user = await register(client)
    first = await client.post("/auth/refresh", json={"refresh_token": user["refresh_token"]})
    assert first.status_code == 200
    reused = await client.post("/auth/refresh", json={"refresh_token": user["refresh_token"]})
    assert reused.status_code == 401


async def test_protected_route_requires_token(client):
    assert (await client.get("/auth/me")).status_code == 401
    bad = await client.get("/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert bad.status_code == 401


async def test_login_is_rate_limited(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_PER_MINUTE", 3)
    body = {"email": unique_email(), "password": "whatever-password"}
    statuses = [(await client.post("/auth/login", json=body)).status_code for _ in range(4)]
    assert statuses == [401, 401, 401, 429]
    blocked = await client.post("/auth/login", json=body)
    assert int(blocked.headers["Retry-After"]) >= 1
