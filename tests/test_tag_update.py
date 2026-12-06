"""修改标签字段：名称、定义、别名、排序；无变化不写历史。"""

from __future__ import annotations

from uuid import UUID, uuid4

from tests.helpers import (
    OTHER_ADMIN_ID,
    OTHER_ORG_ID,
    audit_rows,
    create_tag,
    fetch_tag,
    headers,
    history_rows,
    review,
)


def _patch(client, tag_id: str, payload: dict, hdrs: dict | None = None):
    return client.patch(
        f"/api/taxonomy/tags/{tag_id}", json=payload, headers=hdrs or headers()
    )


def test_update_all_editable_fields(client, owner_session, seeded_dict):
    tag = create_tag(
        client,
        code="manufacturing",
        name="制造业",
        definition="旧定义",
        aliases=["工业"],
        sort_order=5,
    )
    resp = _patch(
        client,
        tag["id"],
        {
            "name": "制造业（新）",
            "definition": "覆盖离散制造与流程制造",
            "aliases": ["工业", "制造"],
            "sort_order": 9,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "制造业（新）"
    assert body["definition"] == "覆盖离散制造与流程制造"
    assert body["aliases"] == ["工业", "制造"]
    assert body["sort_order"] == 9

    hist = history_rows(owner_session, UUID(tag["id"]))[-1]
    assert hist.action == "updated"
    assert hist.changed_fields == ["aliases", "definition", "name", "sort_order"]
    assert hist.before["name"] == "制造业"
    assert hist.after["name"] == "制造业（新）"

    audits = audit_rows(owner_session, "taxonomy.tag.updated")
    assert len(audits) == 1
    assert audits[0].payload["changed_fields"] == [
        "aliases",
        "definition",
        "name",
        "sort_order",
    ]


def test_update_definition_to_null_clears_it(client, owner_session, seeded_dict):
    tag = create_tag(client, code="clearable", name="可清空", definition="有定义")
    resp = _patch(client, tag["id"], {"definition": None})
    assert resp.status_code == 200, resp.text
    assert resp.json()["definition"] is None
    assert fetch_tag(owner_session, UUID(tag["id"])).definition is None


def test_empty_patch_returns_422(client, seeded_dict):
    tag = create_tag(client, code="empty_patch", name="X")
    resp = _patch(client, tag["id"], {})
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "empty_patch"


def test_unknown_field_returns_422(client, seeded_dict):
    tag = create_tag(client, code="extra", name="X")
    resp = _patch(client, tag["id"], {"status": "active"})
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "invalid_request"


def test_null_name_returns_422(client, owner_session, seeded_dict):
    tag = create_tag(client, code="null_name", name="X")
    resp = _patch(client, tag["id"], {"name": None})
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "invalid_request"
    assert fetch_tag(owner_session, UUID(tag["id"])).name == "X"


def test_update_unknown_tag_returns_404(client, seeded_dict):
    resp = _patch(client, str(uuid4()), {"name": "无"})
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "tag_not_found"


def test_update_other_org_tag_returns_404(client, seeded_dict):
    tag = create_tag(client, code="org_scoped", name="本组织")
    other = headers(actor=OTHER_ADMIN_ID, org=OTHER_ORG_ID)
    resp = _patch(client, tag["id"], {"name": "越权改名"}, hdrs=other)
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"]["code"] == "tag_not_found"


def test_no_actual_change_writes_no_history(client, owner_session, seeded_dict):
    tag = create_tag(client, code="stable", name="不变")
    before = len(history_rows(owner_session, UUID(tag["id"])))
    resp = _patch(client, tag["id"], {"name": "不变", "sort_order": 0})
    assert resp.status_code == 200, resp.text
    assert len(history_rows(owner_session, UUID(tag["id"]))) == before
    assert audit_rows(owner_session, "taxonomy.tag.updated") == []


def test_update_active_tag_keeps_activation(client, owner_session, seeded_dict):
    tag = create_tag(client, code="activated_edit", name="已生效待改名")
    assert review(client, tag["id"]).status_code == 200
    resp = _patch(client, tag["id"], {"name": "生效后改名"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "active"
    assert body["activated_at"] is not None
    assert body["name"] == "生效后改名"
