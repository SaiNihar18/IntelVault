"""Quality monitoring: metrics recording, feedback, access control and drift."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update

from app.core.errors import LLMServiceError
from app.db.session import async_session_maker
from app.models.chat_metric import ChatMetric
from app.models.document_chunk import DocumentChunk
from app.services import chat_service
from tests.conftest import add_member, create_workspace, register, upload

DOC = b"# Policy\n\n## Leave\n\nEmployees receive 24 days of paid annual leave.\n"


async def _ask(client, user, ws, question="How many days of annual leave?", **extra):
    return await client.post(f"/workspaces/{ws}/chat/messages", json={"question": question, **extra}, headers=user["headers"])


async def _metrics(ws: str) -> list[ChatMetric]:
    async with async_session_maker() as session:
        rows = await session.execute(select(ChatMetric).where(ChatMetric.workspace_id == UUID(ws)))
        return list(rows.scalars())


async def test_each_answer_records_metrics_without_text(client):
    owner = await register(client)
    ws = await create_workspace(client, owner)
    await upload(client, owner, ws, "policy.md", DOC)
    res = await _ask(client, owner, ws)
    assert res.status_code == 201

    [metric] = await _metrics(ws)
    assert metric.status == "ok"
    assert str(metric.assistant_message_id) == res.json()["assistant_message_id"]
    assert metric.total_ms > 0 and metric.retrieval_ms is not None and metric.generation_ms is not None
    assert metric.used_context and metric.cited_count == 1 and not metric.declined
    assert metric.llm_model == "deterministic" and metric.embedding_model == "deterministic-hash"
    assert not hasattr(metric, "question") and not hasattr(metric, "answer")


async def test_feedback_round_trip_and_ownership(client):
    owner = await register(client)
    ws = await create_workspace(client, owner)
    await upload(client, owner, ws, "policy.md", DOC)
    body = (await _ask(client, owner, ws)).json()
    message_id = body["assistant_message_id"]
    url = f"/workspaces/{ws}/chat/messages/{message_id}/feedback"

    assert (await client.post(url, json={"rating": -1}, headers=owner["headers"])).json()["feedback"] == -1
    history = await client.get(
        f"/workspaces/{ws}/chat/sessions/{body['chat_session_id']}/messages", headers=owner["headers"]
    )
    answer = history.json()["messages"][1]
    assert answer["feedback"] == -1 and answer["feedback_enabled"] is True
    assert history.json()["messages"][0]["feedback_enabled"] is False  # user messages are not rated

    assert (await client.post(url, json={"rating": 0}, headers=owner["headers"])).json()["feedback"] is None

    # Another member cannot rate someone else's answer.
    member = await add_member(client, owner, ws, "analyst")
    assert (await client.post(url, json={"rating": 1}, headers=member["headers"])).status_code == 404
    assert (await client.post(url, json={"rating": 5}, headers=owner["headers"])).status_code == 422


async def test_failed_question_is_recorded_as_error(client, monkeypatch):
    owner = await register(client)
    ws = await create_workspace(client, owner)

    class Down:
        model_name = "down"

        async def generate_answer(self, *args, **kwargs):
            raise LLMServiceError("groq-chat: HTTP 503")

    monkeypatch.setattr(chat_service, "get_chat_completion_provider", lambda: Down())
    assert (await _ask(client, owner, ws, "hello there friend")).status_code == 503
    [metric] = await _metrics(ws)
    assert metric.status == "error" and metric.error_type == "LLMServiceError"
    assert metric.assistant_message_id is None


async def test_quality_report_is_owner_only(client):
    owner = await register(client)
    ws = await create_workspace(client, owner)
    await upload(client, owner, ws, "policy.md", DOC)
    await _ask(client, owner, ws)

    report = await client.get(f"/workspaces/{ws}/quality?days=7", headers=owner["headers"])
    assert report.status_code == 200
    data = report.json()
    assert data["summary"]["questions"] == 1
    assert data["summary"]["answered_from_documents_rate"] == 1.0
    assert len(data["daily"]) == 7 and data["daily"][-1]["questions"] == 1
    assert data["drift"]["question_similarity"]["level"] == "insufficient_data"

    analyst = await add_member(client, owner, ws, "analyst")
    assert (await client.get(f"/workspaces/{ws}/quality", headers=analyst["headers"])).status_code == 403


async def test_drift_detects_shift_in_question_similarity(client):
    owner = await register(client)
    ws = await create_workspace(client, owner)
    now = datetime.now(UTC)
    async with async_session_maker() as session:
        for i in range(30):
            # Baseline: questions matched the documents well; recently: much worse, more declines.
            session.add(
                ChatMetric(
                    workspace_id=UUID(ws), status="ok", total_ms=900, best_similarity=0.80 + (i % 5) * 0.01,
                    declined=False, created_at=now - timedelta(days=20, minutes=i),
                )
            )
            session.add(
                ChatMetric(
                    workspace_id=UUID(ws), status="ok", total_ms=900, best_similarity=0.62 + (i % 5) * 0.01,
                    declined=i % 2 == 0, created_at=now - timedelta(days=1, minutes=i),
                )
            )
        await session.commit()

    drift = (await client.get(f"/workspaces/{ws}/quality", headers=owner["headers"])).json()["drift"]
    assert drift["question_similarity"]["level"] == "significant"
    assert drift["question_similarity"]["recent_mean"] < drift["question_similarity"]["baseline_mean"]
    assert drift["decline_rate"]["change_points"] == 50.0
    assert drift["decline_rate"]["level"] == "significant"


async def test_content_drift_compares_new_and_existing_chunks(client):
    owner = await register(client)
    ws = await create_workspace(client, owner)
    sections = "".join(f"## Topic {i}\n\nDetails about subject number {i} and its rules.\n\n" for i in range(50))
    doc = (await upload(client, owner, ws, "big.md", f"# Big\n\n{sections}".encode())).json()["document"]
    async with async_session_maker() as session:
        ids = (
            await session.execute(
                select(DocumentChunk.id).where(DocumentChunk.document_id == UUID(doc["id"])).order_by(DocumentChunk.chunk_index)
            )
        ).scalars().all()
        assert len(ids) >= 40
        # Pretend the first half was uploaded three weeks ago.
        await session.execute(
            update(DocumentChunk)
            .where(DocumentChunk.id.in_(ids[: len(ids) // 2]))
            .values(created_at=datetime.now(UTC) - timedelta(days=21))
        )
        await session.commit()

    content = (await client.get(f"/workspaces/{ws}/quality", headers=owner["headers"])).json()["drift"]["content"]
    assert content["recent_chunks"] >= 20 and content["baseline_chunks"] >= 20
    assert content["level"] != "insufficient_data"
    assert -1.0 <= content["similarity"] <= 1.0
