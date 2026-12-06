"""修改上级：子树 path/level 重算、环检测、历史逐条记录。

对应验收 1：修改上级后本标签及其子标签的 path 都被更新。
"""

from __future__ import annotations

from uuid import UUID

from tests.helpers import (
    audit_rows,
    create_dict,
    create_tag,
    fetch_tag,
    headers,
    history_rows,
)


def _patch(client, tag_id: str, payload: dict, hdrs: dict | None = None):
    return client.patch(
        f"/api/taxonomy/tags/{tag_id}", json=payload, headers=hdrs or headers()
    )


def _build_tree(client):
    root = create_tag(client, code="aa", name="A")
    child = create_tag(client, code="bb", name="B", parent_id=root["id"])
    grandchild = create_tag(client, code="cc", name="C", parent_id=child["id"])
    great = create_tag(client, code="dd", name="D", parent_id=grandchild["id"])
    return root, child, grandchild, great


def test_move_leaf_updates_only_its_own_path(client, owner_session, seeded_dict):
    root = create_tag(client, code="aa", name="A")
    other = create_tag(client, code="xx", name="X")
    leaf = create_tag(client, code="leaf", name="叶子", parent_id=root["id"])
    before_history = len(history_rows(owner_session, UUID(leaf["id"])))

    resp = _patch(client, leaf["id"], {"parent_id": other["id"]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["path"] == "/industry/xx/leaf"
    assert resp.json()["level"] == 2
    assert len(history_rows(owner_session, UUID(leaf["id"]))) == before_history + 1
    # 其它节点不受影响
    assert fetch_tag(owner_session, UUID(root["id"])).path == "/industry/aa"
    assert fetch_tag(owner_session, UUID(other["id"])).path == "/industry/xx"


def test_move_subtree_rewrites_path_and_level(client, owner_session, seeded_dict):
    """验收 1：改上级后本标签与所有子标签的 path/level 都更新。"""
    _root, child, grandchild, great = _build_tree(client)
    other = create_tag(client, code="xx", name="X")

    resp = _patch(client, child["id"], {"parent_id": other["id"]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["path"] == "/industry/xx/bb"
    assert resp.json()["level"] == 2

    expected = {
        child["id"]: ("/industry/xx/bb", 2),
        grandchild["id"]: ("/industry/xx/bb/cc", 3),
        great["id"]: ("/industry/xx/bb/cc/dd", 4),
    }
    for tag_id, (path, level) in expected.items():
        row = fetch_tag(owner_session, UUID(tag_id))
        assert row.path == path, (tag_id, row.path)
        assert row.level == level, (tag_id, row.level)

    assert fetch_tag(owner_session, UUID(child["id"])).parent_id == UUID(other["id"])
    # 原父节点保持不变
    assert fetch_tag(owner_session, UUID(_root["id"])).path == "/industry/aa"


def test_move_to_root_resets_levels(client, owner_session, seeded_dict):
    _root, child, grandchild, great = _build_tree(client)

    resp = _patch(client, child["id"], {"parent_id": None})
    assert resp.status_code == 200, resp.text
    assert resp.json()["path"] == "/industry/bb"
    assert resp.json()["level"] == 1
    assert resp.json()["parent_id"] is None

    assert fetch_tag(owner_session, UUID(grandchild["id"])).path == "/industry/bb/cc"
    assert fetch_tag(owner_session, UUID(grandchild["id"])).level == 2
    assert fetch_tag(owner_session, UUID(great["id"])).path == "/industry/bb/cc/dd"
    assert fetch_tag(owner_session, UUID(great["id"])).level == 3


def test_move_writes_history_for_every_changed_tag(client, owner_session, seeded_dict):
    _root, child, grandchild, great = _build_tree(client)
    _patch(client, child["id"], {"parent_id": None})

    child_hist = history_rows(owner_session, UUID(child["id"]))[-1]
    assert child_hist.action == "parent_changed"
    assert set(child_hist.changed_fields) >= {"parent_id", "path", "level"}
    assert child_hist.before["path"] == "/industry/aa/bb"
    assert child_hist.after["path"] == "/industry/bb"

    for tag_id, old_path, new_path, old_level, new_level in (
        (grandchild["id"], "/industry/aa/bb/cc", "/industry/bb/cc", 3, 2),
        (great["id"], "/industry/aa/bb/cc/dd", "/industry/bb/cc/dd", 4, 3),
    ):
        row = history_rows(owner_session, UUID(tag_id))[-1]
        assert row.action == "path_cascaded"
        assert row.changed_fields == ["path", "level"]
        assert row.before == {"id": tag_id, "path": old_path, "level": old_level}
        assert row.after == {"id": tag_id, "path": new_path, "level": new_level}

    audits = audit_rows(owner_session, "taxonomy.tag.parent_changed")
    assert len(audits) == 1
    assert audits[0].payload["affected_descendants"] == 2
    assert audits[0].payload["path"] == "/industry/bb"


def test_move_cycle_to_self_returns_422(client, owner_session, seeded_dict):
    _root, child, _grandchild, _great = _build_tree(client)
    resp = _patch(client, child["id"], {"parent_id": child["id"]})
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "tag_parent_cycle"
    assert fetch_tag(owner_session, UUID(child["id"])).path == "/industry/aa/bb"


def test_move_cycle_to_descendant_returns_422(client, owner_session, seeded_dict):
    root, _child, grandchild, _great = _build_tree(client)
    resp = _patch(client, root["id"], {"parent_id": grandchild["id"]})
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "tag_parent_cycle"
    assert fetch_tag(owner_session, UUID(root["id"])).path == "/industry/aa"
    assert (
        fetch_tag(owner_session, UUID(grandchild["id"])).path
        == "/industry/aa/bb/cc"
    )


def test_move_to_parent_in_other_dict_returns_409(client, owner_session, seeded_dict):
    _root, child, _grandchild, _great = _build_tree(client)
    create_dict(owner_session, code="region", name="区域")
    foreign = create_tag(client, dict_code="region", code="east", name="华东")
    resp = _patch(client, child["id"], {"parent_id": foreign["id"]})
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "parent_dict_mismatch"


def test_move_to_missing_parent_returns_404(client, seeded_dict):
    _root, child, _grandchild, _great = _build_tree(client)
    resp = _patch(
        client, child["id"], {"parent_id": "99999999-9999-4999-8999-999999999999"}
    )
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "parent_not_found"


def test_same_parent_patch_is_idempotent_and_writes_no_history(
    client, owner_session, seeded_dict
):
    root, child, _grandchild, _great = _build_tree(client)
    before = len(history_rows(owner_session, UUID(child["id"])))
    resp = _patch(client, child["id"], {"parent_id": root["id"]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["path"] == "/industry/aa/bb"
    assert len(history_rows(owner_session, UUID(child["id"]))) == before
    assert audit_rows(owner_session, "taxonomy.tag.parent_changed") == []
