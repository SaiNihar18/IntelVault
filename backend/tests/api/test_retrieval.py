"""Hybrid retrieval against real Postgres (pgvector + full-text search)."""

from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import async_session_maker
from app.models.document_chunk import DocumentChunk
from app.services import retrieval_service
from app.services.embedding_service import DeterministicEmbeddingProvider
from tests.conftest import create_workspace, register, upload

HANDBOOK = b"""# Handbook

## Sick leave

Employees receive 12 days of paid sick leave. A medical certificate is required after 3 days.

## Remote work

Employees may work remotely for up to 3 days per week with manager approval.
"""

SPEC = b"""# Atlas X7 specification

## Payload

The robot arm has a rated payload of 12 kg and a reach of 1,300 mm.
"""


@pytest.fixture
async def workspace_with_docs(client):
    owner = await register(client)
    ws = await create_workspace(client, owner)
    handbook = (await upload(client, owner, ws, "handbook.md", HANDBOOK)).json()["document"]
    spec = (await upload(client, owner, ws, "spec.md", SPEC)).json()["document"]
    return owner, UUID(ws), UUID(handbook["id"]), UUID(spec["id"])


async def _retrieve(workspace_id: UUID, question: str, **kwargs):
    async with async_session_maker() as session:
        return await retrieval_service.retrieve_relevant_chunks(
            session, workspace_id=workspace_id, question=question, **kwargs
        )


async def test_chunks_are_stored_with_vectors_and_model(workspace_with_docs):
    _, _, handbook_id, _ = workspace_with_docs
    async with async_session_maker() as session:
        rows = (
            await session.execute(
                select(DocumentChunk.embedding_model, DocumentChunk.chunk_metadata).where(
                    DocumentChunk.document_id == handbook_id
                )
            )
        ).all()
    assert rows and all(model == "deterministic-hash" for model, _ in rows)
    assert {meta.get("section") for _, meta in rows} == {"Handbook > Sick leave", "Handbook > Remote work"}


async def test_keyword_search_ranks_the_right_section_first(workspace_with_docs):
    _, ws, handbook_id, spec_id = workspace_with_docs
    results = await _retrieve(ws, "When do I need a medical certificate for sick leave?")
    assert results[0].document_id == handbook_id
    assert "Sick leave" in results[0].content
    assert results[0].lexical_score and results[0].lexical_score > 0

    payload = await _retrieve(ws, "What payload can the robot arm lift?")
    assert payload[0].document_id == spec_id


async def test_vectors_from_another_model_are_never_compared(workspace_with_docs, monkeypatch):
    _, ws, _, _ = workspace_with_docs

    class OtherModel(DeterministicEmbeddingProvider):
        model_name = "some-other-model"

    monkeypatch.setattr(retrieval_service, "get_embedding_provider", lambda: OtherModel(768))
    monkeypatch.setattr(settings, "RETRIEVAL_MODE", "vector")
    assert await _retrieve(ws, "sick leave certificate") == []

    # Hybrid mode still answers from full-text search while vectors are stale.
    monkeypatch.setattr(settings, "RETRIEVAL_MODE", "hybrid")
    assert await _retrieve(ws, "sick leave certificate")


async def test_pinned_documents_fall_back_to_their_opening_chunks(workspace_with_docs):
    _, ws, _, spec_id = workspace_with_docs
    results = await _retrieve(ws, "zzqx unrelated gibberish", document_ids=[spec_id])
    assert results and all(r.document_id == spec_id for r in results)


async def test_reprocessing_replaces_chunks_instead_of_duplicating(client, workspace_with_docs):
    owner, ws, handbook_id, _ = workspace_with_docs

    async def chunk_count() -> int:
        async with async_session_maker() as session:
            return (
                await session.execute(select(func.count()).where(DocumentChunk.document_id == handbook_id))
            ).scalar_one()

    before = await chunk_count()
    res = await client.post(f"/workspaces/{ws}/documents/{handbook_id}/reprocess", headers=owner["headers"])
    assert res.status_code == 202
    assert await chunk_count() == before

    results = await _retrieve(ws, "remote work days per week")
    assert results[0].version_number == 2
