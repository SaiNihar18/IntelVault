from tests.conftest import create_workspace, register, upload


async def _share(client, owner, ws, doc_id, **body):
    res = await client.post(
        f"/workspaces/{ws}/documents/{doc_id}/shares",
        json={"expires_in_hours": 1, **body},
        headers=owner["headers"],
    )
    assert res.status_code == 201, res.text
    return res.json()


async def test_share_link_max_uses_and_revocation(client):
    owner = await register(client)
    ws = await create_workspace(client, owner)
    doc = (await upload(client, owner, ws, content=b"shared content")).json()["document"]

    link = await _share(client, owner, ws, doc["id"], max_uses=1)
    token = link["share_token"]

    meta = await client.get(f"/shares/{token}")
    assert meta.status_code == 200
    assert meta.json()["document"]["id"] == doc["id"]

    first = await client.get(f"/shares/{token}/download")
    assert first.status_code == 200
    assert first.content == b"shared content"
    assert (await client.get(f"/shares/{token}/download")).status_code == 410

    other = await _share(client, owner, ws, doc["id"])
    revoke = await client.delete(
        f"/workspaces/{ws}/documents/{doc['id']}/shares/{other['link']['id']}", headers=owner["headers"]
    )
    assert revoke.status_code == 200
    assert (await client.get(f"/shares/{other['share_token']}")).status_code == 410


async def test_unknown_token_is_404(client):
    assert (await client.get("/shares/does-not-exist")).status_code == 404
