from app.core.errors import LLMServiceError
from app.services import chat_service
from tests.conftest import create_workspace, register, upload


async def test_question_is_answered_with_sources(client):
    owner = await register(client)
    ws = await create_workspace(client, owner)
    await upload(client, owner, ws, content=b"The quarterly revenue grew 12 percent in the north region.")

    res = await client.post(
        f"/workspaces/{ws}/chat/messages",
        json={"question": "How much did quarterly revenue grow?"},
        headers=owner["headers"],
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["answer"]
    assert body["sources"], "the uploaded chunk should be cited"

    history = await client.get(
        f"/workspaces/{ws}/chat/sessions/{body['chat_session_id']}/messages", headers=owner["headers"]
    )
    assert [m["role"] for m in history.json()["messages"]] == ["user", "assistant"]


async def test_llm_outage_returns_503_and_persists_nothing(client, monkeypatch):
    owner = await register(client)
    ws = await create_workspace(client, owner)

    class DownProvider:
        async def generate_answer(self, *args, **kwargs):
            raise LLMServiceError("groq-chat: HTTP 503")

    monkeypatch.setattr(chat_service, "get_chat_completion_provider", lambda: DownProvider())
    res = await client.post(f"/workspaces/{ws}/chat/messages", json={"question": "hello?"}, headers=owner["headers"])
    assert res.status_code == 503
    assert "groq" not in res.json()["detail"].lower()

    sessions = await client.get(f"/workspaces/{ws}/chat/sessions", headers=owner["headers"])
    assert sessions.json()["sessions"] == []
