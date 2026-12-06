"""历史与审计：同事务、append-only、失败回滚不留半条记录。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.iam import Principal
from app.schemas import TagUpdate
from app import service as service_module
from tests.helpers import (
    ADMIN_ID,
    ORG_ID,
    SITE_ID,
    audit_rows,
    create_tag,
    fetch_tag,
    headers,
    history_rows,
    review,
)


def test_history_is_append_only_for_app_role(app_engine, client, seeded_dict):
    create_tag(client, code="append_only", name="历史只读")
    with pytest.raises(ProgrammingError):
        with app_engine.begin() as conn:
            conn.execute(text("UPDATE taxonomy_tag_history SET action = 'deleted'"))
    with pytest.raises(ProgrammingError):
        with app_engine.begin() as conn:
            conn.execute(text("DELETE FROM taxonomy_tag_history"))
    with pytest.raises(ProgrammingError):
        with app_engine.begin() as conn:
            conn.execute(text("TRUNCATE taxonomy_tag_history"))


def test_audit_is_append_only_for_app_role(app_engine, client, seeded_dict):
    create_tag(client, code="audit_only", name="审计只读")
    with pytest.raises(ProgrammingError):
        with app_engine.begin() as conn:
            conn.execute(text("UPDATE taxonomy_audit_log SET action = 'x'"))
    with pytest.raises(ProgrammingError):
        with app_engine.begin() as conn:
            conn.execute(text("DELETE FROM taxonomy_audit_log"))


def test_audit_payload_records_changed_fields(client, owner_session, seeded_dict):
    tag = create_tag(client, code="payload", name="原名")
    client.patch(
        f"/api/taxonomy/tags/{tag['id']}",
        json={"name": "新名"},
        headers=headers(request_id="req-audit-1"),
    )
    audits = audit_rows(owner_session, "taxonomy.tag.updated")
    assert len(audits) == 1
    event = audits[0]
    assert event.resource_type == "taxonomy_tag"
    assert event.resource_id == UUID(tag["id"])
    assert event.payload["changed_fields"] == ["name"]
    assert event.request_id == "req-audit-1"
    assert event.actor_id == ADMIN_ID


def test_audit_failure_rolls_back_business_change_and_history(
    client, owner_session, app_engine, seeded_dict, monkeypatch
):
    """审计 SDK 失败时，业务修改与历史必须一起回滚。"""

    tag = create_tag(client, code="rollback", name="回滚用例")
    tag_id = UUID(tag["id"])
    before_history = len(history_rows(owner_session, tag_id))

    def boom(_session):
        raise RuntimeError("audit sdk unavailable")

    monkeypatch.setattr(service_module, "build_audit_client", boom)

    principal = Principal(
        actor_id=ADMIN_ID,
        roles=frozenset({"knowledge_admin"}),
        org_id=ORG_ID,
        site_id=SITE_ID,
    )
    with Session(app_engine) as session:
        with pytest.raises(RuntimeError):
            service_module.update_tag(
                session, principal, tag_id, TagUpdate(name="不应落库")
            )
        session.rollback()

    assert fetch_tag(owner_session, tag_id).name == "回滚用例"
    assert len(history_rows(owner_session, tag_id)) == before_history
    assert audit_rows(owner_session, "taxonomy.tag.updated") == []


def test_history_endpoint_lists_rows_in_order(client, owner_session, seeded_dict):
    tag = create_tag(client, code="history_api", name="历史接口")
    assert review(client, tag["id"]).status_code == 200
    client.patch(
        f"/api/taxonomy/tags/{tag['id']}",
        json={"sort_order": 7},
        headers=headers(),
    )
    resp = client.get(f"/api/taxonomy/tags/{tag['id']}/history", headers=headers())
    assert resp.status_code == 200, resp.text
    rows = resp.json()
    assert [row["action"] for row in rows] == ["created", "activated", "updated"]
    assert rows[0]["before"] is None
    assert rows[1]["after"]["status"] == "active"
    assert rows[2]["changed_fields"] == ["sort_order"]


def test_history_unknown_tag_returns_404(client, seeded_dict):
    resp = client.get(f"/api/taxonomy/tags/{uuid4()}/history", headers=headers())
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "tag_not_found"
