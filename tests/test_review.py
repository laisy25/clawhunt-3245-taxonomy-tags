"""复核接缝：approve 生效、reject 保持草稿。"""

from __future__ import annotations

from uuid import UUID, uuid4

from tests.helpers import (
    ADMIN_ID,
    audit_rows,
    create_tag,
    fetch_tag,
    headers,
    history_rows,
    review,
)


def test_approve_activates_tag(client, owner_session, seeded_dict):
    tag = create_tag(client, code="to_activate", name="待生效")
    resp = review(client, tag["id"], note="定义完整，准予生效")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "active"
    assert body["activated_at"] is not None
    assert body["reviewed_by"] == str(ADMIN_ID)
    assert body["review_note"] == "定义完整，准予生效"

    row = fetch_tag(owner_session, UUID(tag["id"]))
    assert row.activated_at is not None

    hist = history_rows(owner_session, UUID(tag["id"]))[-1]
    assert hist.action == "activated"
    assert set(hist.changed_fields) == {
        "status",
        "activated_at",
        "reviewed_by",
        "reviewed_at",
        "review_note",
    }
    assert audit_rows(owner_session, "taxonomy.tag.activated")


def test_reject_keeps_draft_and_tag_is_still_deletable(client, owner_session, seeded_dict):
    tag = create_tag(client, code="to_reject", name="待驳回")
    resp = review(client, tag["id"], decision="reject", note="与现有标签重复")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "draft"
    assert body["activated_at"] is None
    assert body["review_note"] == "与现有标签重复"

    del_resp = client.delete(f"/api/taxonomy/tags/{tag['id']}", headers=headers())
    assert del_resp.status_code == 204, del_resp.text
    assert fetch_tag(owner_session, UUID(tag["id"])).deleted_at is not None


def test_review_activated_tag_returns_409(client, seeded_dict):
    tag = create_tag(client, code="double_review", name="重复复核")
    assert review(client, tag["id"]).status_code == 200
    second = review(client, tag["id"])
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["code"] == "tag_not_draft"


def test_review_unknown_tag_returns_404(client, seeded_dict):
    resp = review(client, str(uuid4()))
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "tag_not_found"


def test_review_invalid_decision_returns_422(client, seeded_dict):
    tag = create_tag(client, code="bad_decision", name="X")
    resp = client.post(
        f"/api/taxonomy/tags/{tag['id']}/review",
        json={"decision": "maybe"},
        headers=headers(),
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "invalid_request"
