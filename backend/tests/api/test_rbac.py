"""Every role gets exactly the permissions in the README's access-control table."""

import pytest

from tests.conftest import add_member, create_workspace, register, upload


@pytest.fixture
async def workspace(client):
    owner = await register(client)
    workspace_id = await create_workspace(client, owner)
    return owner, workspace_id


@pytest.mark.parametrize(
    ("role", "can_upload", "can_download", "can_view_audit", "can_share"),
    [
        ("analyst", True, True, False, True),
        ("reviewer", False, True, False, False),
        ("guest", False, False, False, False),
    ],
)
async def test_role_permissions(client, workspace, role, can_upload, can_download, can_view_audit, can_share):
    owner, workspace_id = workspace
    doc = (await upload(client, owner, workspace_id)).json()["document"]
    member = await add_member(client, owner, workspace_id, role)
    h = member["headers"]

    assert (await client.get(f"/workspaces/{workspace_id}/documents", headers=h)).status_code == 200

    up = await upload(client, member, workspace_id, filename="member.txt")
    assert (up.status_code == 201) is can_upload

    dl = await client.get(f"/workspaces/{workspace_id}/documents/{doc['id']}/download", headers=h)
    assert (dl.status_code == 200) is can_download

    audit = await client.get(f"/workspaces/{workspace_id}/audit", headers=h)
    assert (audit.status_code == 200) is can_view_audit

    share = await client.post(
        f"/workspaces/{workspace_id}/documents/{doc['id']}/shares",
        json={"expires_in_hours": 1},
        headers=h,
    )
    assert (share.status_code == 201) is can_share

    delete_ws = await client.delete(f"/workspaces/{workspace_id}", headers=h)
    assert delete_ws.status_code == 403


async def test_non_member_is_locked_out(client, workspace):
    _, workspace_id = workspace
    outsider = await register(client)
    res = await client.get(f"/workspaces/{workspace_id}/documents", headers=outsider["headers"])
    assert res.status_code == 403


async def test_member_events_are_audited(client, workspace):
    owner, workspace_id = workspace
    member = await add_member(client, owner, workspace_id, "guest")
    me = await client.get("/auth/me", headers=member["headers"])
    res = await client.patch(
        f"/workspaces/{workspace_id}/members/{me.json()['id']}/role",
        json={"role": "reviewer"},
        headers=owner["headers"],
    )
    assert res.status_code == 200

    events = (await client.get(f"/workspaces/{workspace_id}/audit", headers=owner["headers"])).json()["events"]
    types = [e["event_type"] for e in events]
    assert "member.invited" in types
    assert "member.role_changed" in types
