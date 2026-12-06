"""删除标签：只允许「从未生效过的草稿」，其余 409。

对应验收 2：删除已生效过的标签返回 409。
"""

from __future__ import annotations

from uuid import UUID

from tests.helpers import (
    OTHER_ADMIN_ID,
    OTHER_ORG_ID,
    audit_rows,
    create_tag,
    fetch_tag,
    headers,
    history_rows,
    post_tag,
    review,
)


def _delete(client, tag_id: str, hdrs: dict | None = None):
    return client.delete(
        f"/api/taxonomy/tags/{tag_id}", headers=hdrs or headers()
    )


def test_delete_draft_returns_204_and_soft_deletes(client, owner_session, seeded_dict):
    tag = create_tag(client, code="draft_only", name="纯草稿")
    resp = _delete(client, tag["id"])
    assert resp.status_code == 204, resp.text

    row = fetch_tag(owner_session, UUID(tag["id"]))
    assert row is not None
    assert row.deleted_at is not None

    # 读接口默认过滤软删除
    assert client.get(f"/api/taxonomy/tags/{tag['id']}", headers=headers()).status_code == 404
    listing = client.get("/api/taxonomy/dicts/industry/tags", headers=headers())
    assert listing.status_code == 200
    assert listing.json()["total"] == 0
    assert (
        client.get(
            "/api/taxonomy/dicts/industry/tags?include_deleted=true", headers=headers()
        ).json()["total"]
        == 1
    )

    hist = history_rows(owner_session, UUID(tag["id"]))[-1]
    assert hist.action == "deleted"
    assert hist.changed_fields == ["deleted_at"]
    assert hist.after["deleted_at"] is not None

    audits = audit_rows(owner_session, "taxonomy.tag.deleted")
    assert len(audits) == 1
    assert audits[0].payload["activated_at"] is None


def test_delete_activated_tag_returns_409(client, owner_session, seeded_dict):
    """验收 2：已生效过的标签删除必须 409。"""
    tag = create_tag(client, code="activated", name="已生效")
    approved = review(client, tag["id"])
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "active"

    resp = _delete(client, tag["id"])
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "tag_already_activated"
    assert detail["details"]["activated_at"] is not None

    row = fetch_tag(owner_session, UUID(tag["id"]))
    assert row.deleted_at is None
    assert client.get(f"/api/taxonomy/tags/{tag['id']}", headers=headers()).status_code == 200


def test_delete_rejected_draft_is_allowed(client, owner_session, seeded_dict):
    tag = create_tag(client, code="rejected", name="复核被驳回")
    rejected = review(client, tag["id"], decision="reject", note="定义不清")
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "draft"
    assert rejected.json()["activated_at"] is None

    resp = _delete(client, tag["id"])
    assert resp.status_code == 204, resp.text
    assert fetch_tag(owner_session, UUID(tag["id"])).deleted_at is not None


def test_delete_draft_with_children_returns_409(client, owner_session, seeded_dict):
    parent = create_tag(client, code="parent", name="父")
    create_tag(client, code="child", name="子", parent_id=parent["id"])
    resp = _delete(client, parent["id"])
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "tag_has_children"
    assert fetch_tag(owner_session, UUID(parent["id"])).deleted_at is None


def test_delete_twice_returns_404(client, seeded_dict):
    tag = create_tag(client, code="twice", name="两次")
    assert _delete(client, tag["id"]).status_code == 204
    second = _delete(client, tag["id"])
    assert second.status_code == 404
    assert second.json()["detail"]["code"] == "tag_not_found"


def test_delete_other_org_tag_returns_404(client, seeded_dict):
    tag = create_tag(client, code="guarded", name="受保护")
    other = headers(actor=OTHER_ADMIN_ID, org=OTHER_ORG_ID)
    resp = _delete(client, tag["id"], hdrs=other)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "tag_not_found"


def test_code_stays_reserved_after_soft_delete(client, owner_session, seeded_dict):
    tag = create_tag(client, code="reserved", name="保留 code")
    assert _delete(client, tag["id"]).status_code == 204
    resp = post_tag(client, code="reserved", name="重建同名 code")
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "tag_code_conflict"
