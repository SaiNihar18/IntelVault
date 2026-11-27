"""Answerability gating, citations and conversation memory through the chat API."""

from app.core.config import settings
from app.services import chat_service
from app.services.llm_service import NOT_IN_DOCUMENTS, DeterministicChatProvider
from tests.conftest import create_workspace, register, upload

DOC = b"# Leave policy\n\n## Annual leave\n\nEmployees receive 24 days of paid annual leave per year.\n"


async def _setup(client):
    owner = await register(client)
    ws = await create_workspace(client, owner)
    await upload(client, owner, ws, "leave.md", DOC)
    return owner, ws


async def test_cited_sources_carry_ref_and_section(client):
    owner, ws = await _setup(client)
    res = await client.post(
        f"/workspaces/{ws}/chat/messages", json={"question": "How many days of annual leave?"}, headers=owner["headers"]
    )
    body = res.json()
    assert res.status_code == 201
    assert body["sources"][0]["ref"] == 1
    assert body["sources"][0]["section"] == "Leave policy > Annual leave"
    assert "[1]" in body["answer"]


async def test_unrelated_question_is_gated_and_declined(client, monkeypatch):
    owner, ws = await _setup(client)
    # Every similarity is below this threshold, so no passages reach the model.
    monkeypatch.setattr(settings, "ANSWERABILITY_MIN_SIMILARITY", 1.01)
    res = await client.post(
        f"/workspaces/{ws}/chat/messages",
        json={"question": "Who won the cricket world cup?", "debug_retrieval": True},
        headers=owner["headers"],
    )
    body = res.json()
    assert body["retrieval_debug"]["gated"] is True
    assert body["answer"] == NOT_IN_DOCUMENTS
    assert body["sources"] == []


async def test_follow_up_uses_history_and_rewritten_question(client, monkeypatch):
    owner, ws = await _setup(client)
    seen: dict = {}

    class RecordingProvider(DeterministicChatProvider):
        async def condense_question(self, history, question):
            seen["history"] = [(t.role, t.content) for t in history]
            return "How many days of annual leave do employees get?"

        async def generate_answer(self, question, passages, workspace_name="Unknown", document_count=0, history=None):
            seen["model_history_len"] = len(history or [])
            return await super().generate_answer(question, passages, workspace_name, document_count, history)

    monkeypatch.setattr(chat_service, "get_chat_completion_provider", lambda: RecordingProvider())
    first = await client.post(
        f"/workspaces/{ws}/chat/messages", json={"question": "Tell me about leave"}, headers=owner["headers"]
    )
    session_id = first.json()["chat_session_id"]
    follow = await client.post(
        f"/workspaces/{ws}/chat/messages",
        json={"question": "How many days?", "chat_session_id": session_id, "debug_retrieval": True},
        headers=owner["headers"],
    )
    debug = follow.json()["retrieval_debug"]
    assert seen["history"][0] == ("user", "Tell me about leave")
    assert seen["model_history_len"] == 2
    assert debug["retrieval_question"] == "How many days of annual leave do employees get?"
