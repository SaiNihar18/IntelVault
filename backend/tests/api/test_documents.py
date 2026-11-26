import pytest

from app.core.errors import EmbeddingServiceError
from app.services import document_processing_service
from tests.conftest import create_workspace, register, upload


@pytest.fixture
async def owner_ws(client):
    owner = await register(client)
    return owner, await create_workspace(client, owner)


async def _get_doc(client, owner, workspace_id, doc_id):
    res = await client.get(f"/workspaces/{workspace_id}/documents/{doc_id}", headers=owner["headers"])
    assert res.status_code == 200
    return res.json()


async def test_upload_is_processed_to_ready(client, owner_ws):
    owner, ws = owner_ws
    res = await upload(client, owner, ws, filename="notes.txt")
    assert res.status_code == 201
    doc = res.json()["document"]
    # Content type comes from the validated extension, not the client header.
    assert doc["content_type"] == "text/plain"
    # ASGITransport runs background tasks before returning, so processing is done.
    assert (await _get_doc(client, owner, ws, doc["id"]))["status"] == "ready"


@pytest.mark.parametrize(
    ("filename", "content", "status"),
    [
        ("tool.exe", b"MZ\x90\x00", 415),
        ("fake.pdf", b"not really a pdf", 415),
        ("empty.txt", b"", 400),
        ("big.txt", None, 413),  # generated below: 1 byte over the 1 MB test limit
    ],
    ids=["exe", "fake-pdf", "empty", "too-large"],
)
async def test_invalid_uploads_rejected(client, owner_ws, filename, content, status):
    owner, ws = owner_ws
    if content is None:
        content = b"a" * (1024 * 1024 + 1)
    res = await upload(client, owner, ws, filename=filename, content=content)
    assert res.status_code == status, res.text
    listing = await client.get(f"/workspaces/{ws}/documents", headers=owner["headers"])
    assert listing.json() == []


async def test_duplicate_upload_rejected(client, owner_ws):
    owner, ws = owner_ws
    content = b"identical bytes"
    assert (await upload(client, owner, ws, "a.txt", content)).status_code == 201
    dup = await upload(client, owner, ws, "b.txt", content)
    assert dup.status_code == 409
    assert "a.txt" in dup.json()["detail"]


async def test_failed_processing_shows_safe_message_and_can_retry(client, owner_ws, monkeypatch):
    owner, ws = owner_ws

    class BrokenProvider:
        model_name = "broken"

        async def embed_texts(self, texts):
            raise EmbeddingServiceError("gemini-embeddings: HTTP 503 at https://secret.internal")

    monkeypatch.setattr(document_processing_service, "get_embedding_provider", lambda: BrokenProvider())
    doc = (await upload(client, owner, ws)).json()["document"]
    failed = await _get_doc(client, owner, ws, doc["id"])
    assert failed["status"] == "failed"
    assert "Retry" in failed["error_message"]
    assert "Traceback" not in failed["error_message"]
    assert "secret.internal" not in failed["error_message"]

    monkeypatch.undo()
    res = await client.post(f"/workspaces/{ws}/documents/{doc['id']}/reprocess", headers=owner["headers"])
    assert res.status_code == 202
    recovered = await _get_doc(client, owner, ws, doc["id"])
    assert recovered["status"] == "ready"
    assert recovered["error_message"] is None


async def test_reindex_ready_document_and_audit_trail(client, owner_ws):
    owner, ws = owner_ws
    doc = (await upload(client, owner, ws)).json()["document"]
    res = await client.post(f"/workspaces/{ws}/documents/{doc['id']}/reprocess", headers=owner["headers"])
    assert res.status_code == 202

    deleted = await client.delete(f"/workspaces/{ws}/documents/{doc['id']}", headers=owner["headers"])
    assert deleted.status_code == 204

    events = (await client.get(f"/workspaces/{ws}/audit", headers=owner["headers"])).json()["events"]
    types = {e["event_type"] for e in events}
    assert {"document.uploaded", "document.reprocessed", "document.deleted"} <= types
    deletion = next(e for e in events if e["event_type"] == "document.deleted")
    assert deletion["event_metadata"]["filename"] == doc["filename"]


async def test_download_unicode_filename(client, owner_ws):
    owner, ws = owner_ws
    doc = (await upload(client, owner, ws, filename="résumé 報告.txt", content=b"hello")).json()["document"]
    res = await client.get(f"/workspaces/{ws}/documents/{doc['id']}/download", headers=owner["headers"])
    assert res.status_code == 200
    assert res.content == b"hello"
    expected = "filename*=UTF-8''r%C3%A9sum%C3%A9%20%E5%A0%B1%E5%91%8A.txt"
    assert expected in res.headers["content-disposition"]
