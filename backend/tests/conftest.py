"""Shared test setup.

Environment is pinned *before* the app is imported so tests never read
backend/.env and can never reach Supabase or a paid API. API tests need a
disposable Postgres at TEST_DATABASE_URL; without it they are skipped and
only the unit tests run.
"""

from __future__ import annotations

import os
import tempfile
import threading
import uuid

import pytest

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

os.environ.update(
    {
        "INTELVAULT_ENV_FILE": "",
        "DATABASE_URL": TEST_DATABASE_URL or "postgresql+asyncpg://unused:unused@localhost:1/unused",
        "JWT_SECRET": "test-secret-key-that-is-at-least-32-characters",
        "BCRYPT_ROUNDS": "4",
        "LLM_PROVIDER": "deterministic",
        "GEMINI_API_KEY": "",
        "GROQ_API_KEY": "",
        "COHERE_API_KEY": "",
        "SUPABASE_URL": "",
        "SUPABASE_SERVICE_KEY": "",
        "FILE_STORAGE_ROOT": tempfile.mkdtemp(prefix="intelvault-test-"),
        "ENABLE_OCR": "false",
        "RATE_LIMIT_ENABLED": "false",
        "TRUSTED_PROXY_HOPS": "0",
        "CORS_ORIGINS": "http://frontend.test",
        "MAX_UPLOAD_SIZE_MB": "1",
        # Hash embeddings have no semantic similarity, so the answerability gate is
        # disabled by default; tests that cover it set the threshold explicitly.
        "ANSWERABILITY_MIN_SIMILARITY": "-1",
        "LOG_LEVEL": "WARNING",
    }
)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.rate_limit import limiter  # noqa: E402

API = "/api/v1"
PASSWORD = "correct-horse-battery"


@pytest.fixture(autouse=True)
def _reset_rate_limits(monkeypatch):
    limiter.reset()
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    yield
    limiter.reset()


@pytest.fixture(scope="session")
async def database():
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set; skipping API tests")

    from app.db.session import engine
    from app.main import _run_migrations

    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))

    # Running the real migrations also tests them. Alembic's env.py calls
    # asyncio.run(), so it needs its own thread.
    errors: list[BaseException] = []

    def migrate() -> None:
        try:
            _run_migrations()
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    thread = threading.Thread(target=migrate)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]

    yield engine
    await engine.dispose()


@pytest.fixture
async def client(database):
    from app.main import app

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url=f"http://test{API}") as c:
        yield c


def unique_email(prefix: str = "user") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


async def register(client: httpx.AsyncClient, email: str | None = None) -> dict:
    email = email or unique_email()
    res = await client.post("/auth/register", json={"email": email, "password": PASSWORD})
    assert res.status_code == 201, res.text
    tokens = res.json()
    return {
        "email": email,
        "headers": {"Authorization": f"Bearer {tokens['access_token']}"},
        "refresh_token": tokens["refresh_token"],
    }


async def create_workspace(client: httpx.AsyncClient, owner: dict, name: str = "Test workspace") -> str:
    res = await client.post("/workspaces", json={"name": name}, headers=owner["headers"])
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def add_member(client: httpx.AsyncClient, owner: dict, workspace_id: str, role: str) -> dict:
    member = await register(client)
    res = await client.post(
        f"/workspaces/{workspace_id}/members",
        json={"email": member["email"], "role": role},
        headers=owner["headers"],
    )
    assert res.status_code == 201, res.text
    return member


async def upload(
    client: httpx.AsyncClient,
    user: dict,
    workspace_id: str,
    filename: str = "notes.txt",
    content: bytes | None = None,
) -> httpx.Response:
    if content is None:
        content = f"IntelVault test document {uuid.uuid4()}. The quarterly revenue grew 12 percent.".encode()
    return await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": (filename, content, "application/octet-stream")},
        headers=user["headers"],
    )
