"""新建标签：默认 draft、path/level 推导、校验、历史与审计。"""

from __future__ import annotations

from uuid import UUID, uuid4

from tests.helpers import (
    ADMIN_ID,
    DICT_CODE,
    ORG_ID,
    audit_rows,
    create_dict,
    create_tag,
    fetch_tag,
    headers,
    history_rows,
    post_tag,
)


def test_create_root_tag_defaults_to_draft(client, owner_session, seeded_dict):
    resp = post_tag(
        client,
        name="制造业",
        code="manufacturing",
        definition="离散制造与流程制造",
        aliases=["工业", "制造"],
        sort_order=10,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()

    assert body["status"] == "draft"
    assert body["activated_at"] is None
    assert body["path"] == "/industry/manufacturing"
    assert body["level"] == 1
    assert body["parent_id"] is None
    assert body["aliases"] == ["工业", "制造"]
    assert body["sort_order"] == 10
    assert body["dict_id"] == str(seeded_dict.id)

    row = fetch_tag(owner_session, UUID(body["id"]))
    assert row is not None
    assert row.created_by == ADMIN_ID
    assert row.deleted_at is None
    assert row.activated_at is None

    hist = history_rows(owner_session, UUID(body["id"]))
    assert [h.action for h in hist] == ["created"]
    assert set(hist[0].changed_fields) >= {"code", "path", "level", "status"}

    audits = audit_rows(owner_session, "taxonomy.tag.created")
    assert len(audits) == 1
    assert audits[0].resource_id == UUID(body["id"])
    assert audits[0].payload["path"] == "/industry/manufacturing"


def test_create_child_inherits_parent_path_and_level(client, seeded_dict):
    parent = create_tag(client, code="manufacturing", name="制造业")
    child = create_tag(
        client, code="auto", name="汽车零部件", parent_id=parent["id"]
    )
    assert child["path"] == "/industry/manufacturing/auto"
    assert child["level"] == 2
    assert child["parent_id"] == parent["id"]


def test_create_normalizes_code_and_aliases(client, seeded_dict):
    resp = post_tag(
        client,
        code="  Auto_Mobile ",
        name="  汽车零部件  ",
        aliases=[" 新能源 ", "新能源", "NEV"],
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["code"] == "auto_mobile"
    assert body["name"] == "汽车零部件"
    assert body["aliases"] == ["新能源", "NEV"]


def test_create_rejects_invalid_code(client, seeded_dict):
    for bad_code in ("9bad", "bad code", "a", ""):
        resp = post_tag(client, code=bad_code, name="X")
        assert resp.status_code == 422, (bad_code, resp.text)
        assert resp.json()["detail"]["code"] == "invalid_request"


def test_create_rejects_blank_name(client, seeded_dict):
    resp = post_tag(client, code="blank_name", name="   ")
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "invalid_request"


def test_create_rejects_unknown_field(client, seeded_dict):
    resp = post_tag(client, code="extra_field", name="X", color="red")
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "invalid_request"


def test_create_duplicate_code_returns_409(client, seeded_dict):
    create_tag(client, code="manufacturing", name="制造业")
    resp = post_tag(client, code="manufacturing", name="另一个制造业")
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "tag_code_conflict"


def test_create_unknown_dict_returns_404(client, seeded_dict):
    resp = post_tag(client, dict_code="no_such_dict", code="x1", name="X")
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "dict_not_found"


def test_create_unknown_parent_returns_404(client, seeded_dict):
    resp = post_tag(client, code="orphan", name="孤儿", parent_id=str(uuid4()))
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "parent_not_found"


def test_create_parent_from_other_dict_returns_409(client, owner_session, seeded_dict):
    create_dict(owner_session, code="region", name="区域")
    foreign_parent = create_tag(
        client, dict_code="region", code="east", name="华东"
    )
    resp = post_tag(
        client, dict_code=DICT_CODE, code="cross", name="跨字典", parent_id=foreign_parent["id"]
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "parent_dict_mismatch"


def test_create_under_deleted_parent_returns_404(client, owner_session, seeded_dict):
    parent = create_tag(client, code="temp", name="临时")
    resp = client.delete(
        f"/api/taxonomy/tags/{parent['id']}", headers=headers()
    )
    assert resp.status_code == 204
    resp = post_tag(client, code="child_after_delete", name="子", parent_id=parent["id"])
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "parent_not_found"


def test_request_id_echoed_and_persisted(client, owner_session, seeded_dict):
    resp = post_tag(
        client,
        code="traced",
        name="带链路号",
        hdrs=headers(request_id="req-3245-001"),
    )
    assert resp.status_code == 201, resp.text
    assert resp.headers["X-Request-Id"] == "req-3245-001"
    tag_id = UUID(resp.json()["id"])
    assert history_rows(owner_session, tag_id)[0].request_id == "req-3245-001"
    assert audit_rows(owner_session, "taxonomy.tag.created")[0].request_id == "req-3245-001"
