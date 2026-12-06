"""权限：写接口只有知识管理员与运营主管可用，其余 403。

对应验收 3：非授权角色调用写接口返回 403。
"""

from __future__ import annotations

from uuid import UUID

import pytest

from tests.helpers import (
    ADMIN_ID,
    AUDITOR_ID,
    MEMBER_ID,
    OTHER_ADMIN_ID,
    OTHER_ORG_ID,
    SUPERVISOR_ID,
    headers,
    post_tag,
)


def _patch(client, tag_id: str, payload: dict, hdrs: dict):
    return client.patch(f"/api/taxonomy/tags/{tag_id}", json=payload, headers=hdrs)


def _delete(client, tag_id: str, hdrs: dict):
    return client.delete(f"/api/taxonomy/tags/{tag_id}", headers=hdrs)


def _create(client, hdrs, code="guarded_tag"):
    return post_tag(client, code=code, name="受控标签", hdrs=hdrs)


@pytest.mark.parametrize(
    "roles",
    [("member",), ("auditor",), ("viewer",), ("editor",), ("member", "auditor")],
)
def test_non_writer_roles_cannot_create(client, owner_session, seeded_dict, roles):
    """验收 3：非授权角色（含多角色组合）调用写接口 → 403。"""
    resp = _create(client, headers(actor=MEMBER_ID, roles=roles))
    assert resp.status_code == 403, (roles, resp.text)
    detail = resp.json()["detail"]
    assert detail["code"] == "taxonomy_write_forbidden"
    assert set(detail["details"]["required"]) == {"knowledge_admin", "ops_supervisor"}
    from tests.helpers import count_rows

    assert count_rows(owner_session, "taxonomy_tag") == 0


def test_member_cannot_patch(client, owner_session, seeded_dict):
    tag = _create(client, headers(actor=ADMIN_ID)).json()
    resp = _patch(
        client, tag["id"], {"name": "越权"}, headers(actor=MEMBER_ID, roles=("member",))
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "taxonomy_write_forbidden"

    from tests.helpers import fetch_tag

    assert fetch_tag(owner_session, UUID(tag["id"])).name == "受控标签"


def test_member_cannot_delete(client, seeded_dict):
    tag = _create(client, headers(actor=ADMIN_ID)).json()
    resp = _delete(client, tag["id"], headers(actor=MEMBER_ID, roles=("member",)))
    assert resp.status_code == 403
    got = client.get(f"/api/taxonomy/tags/{tag['id']}", headers=headers())
    assert got.status_code == 200


def test_auditor_cannot_review(client, seeded_dict):
    tag = _create(client, headers(actor=ADMIN_ID)).json()
    resp = client.post(
        f"/api/taxonomy/tags/{tag['id']}/review",
        json={"decision": "approve"},
        headers=headers(actor=AUDITOR_ID, roles=("auditor",)),
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "taxonomy_write_forbidden"


@pytest.mark.parametrize(
    "actor,role",
    [(ADMIN_ID, "knowledge_admin"), (SUPERVISOR_ID, "ops_supervisor")],
)
def test_both_authorized_roles_can_write(client, seeded_dict, actor, role):
    resp = _create(client, headers(actor=actor, roles=(role,)), code=f"ok_{role}")
    assert resp.status_code == 201, resp.text
    tag = resp.json()
    patched = _patch(
        client, tag["id"], {"sort_order": 3}, headers(actor=actor, roles=(role,))
    )
    assert patched.status_code == 200
    assert patched.json()["sort_order"] == 3
    assert _delete(client, tag["id"], headers(actor=actor, roles=(role,))).status_code == 204


def test_combined_roles_are_unioned(client, seeded_dict):
    resp = _create(
        client,
        headers(actor=MEMBER_ID, roles=("member", "knowledge_admin")),
        code="union_role",
    )
    assert resp.status_code == 201, resp.text


def test_missing_actor_returns_401(client, seeded_dict):
    resp = client.post(
        "/api/taxonomy/dicts/industry/tags",
        json={"code": "no_actor", "name": "无身份"},
        headers={"X-Actor-Roles": "knowledge_admin"},
    )
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "actor_required"


def test_invalid_actor_uuid_returns_401(client, seeded_dict):
    resp = client.post(
        "/api/taxonomy/dicts/industry/tags",
        json={"code": "bad_actor", "name": "身份损坏"},
        headers={"X-Actor-Id": "not-a-uuid", "X-Actor-Roles": "knowledge_admin"},
    )
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "invalid_actor"


def test_unknown_role_returns_403(client, seeded_dict):
    resp = _create(
        client, headers(actor=MEMBER_ID, roles=("super_admin",)), code="unknown_role"
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "taxonomy_write_forbidden"


def test_read_endpoints_open_to_any_authenticated_role(client, seeded_dict):
    tag = _create(client, headers(actor=ADMIN_ID)).json()
    reader = headers(actor=MEMBER_ID, roles=("member",))
    assert client.get("/api/taxonomy/dicts/industry/tags", headers=reader).status_code == 200
    assert client.get(f"/api/taxonomy/tags/{tag['id']}", headers=reader).status_code == 200
    assert (
        client.get(f"/api/taxonomy/tags/{tag['id']}/history", headers=reader).status_code
        == 200
    )


def test_cross_org_write_is_hidden_as_404(client, seeded_dict):
    tag = _create(client, headers(actor=ADMIN_ID)).json()
    outsider = headers(
        actor=OTHER_ADMIN_ID, roles=("knowledge_admin",), org=OTHER_ORG_ID
    )
    assert _patch(client, tag["id"], {"name": "跨组织"}, outsider).status_code == 404
    assert _delete(client, tag["id"], outsider).status_code == 404
    from tests.helpers import post_tag as post

    resp = post(client, code="outsider", name="X", hdrs=outsider)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "dict_not_found"
