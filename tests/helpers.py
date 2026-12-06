"""测试夹具：虚构身份、请求头、建标签、DB 断言辅助。"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, text

from app.models import TaxonomyAuditLog, TaxonomyTag, TaxonomyTagHistory

ORG_ID = UUID("11111111-1111-4111-8111-111111111111")
OTHER_ORG_ID = UUID("33333333-3333-4333-8333-333333333333")
SITE_ID = UUID("22222222-2222-4222-8222-222222222222")
OTHER_SITE_ID = UUID("44444444-4444-4444-8444-444444444444")

ADMIN_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")  # knowledge_admin
SUPERVISOR_ID = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")  # ops_supervisor
MEMBER_ID = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")  # member
AUDITOR_ID = UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd")  # auditor
OTHER_ADMIN_ID = UUID("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")

DICT_CODE = "industry"


def headers(
    actor: UUID = ADMIN_ID,
    roles: tuple[str, ...] = ("knowledge_admin",),
    org: UUID = ORG_ID,
    site: UUID = SITE_ID,
    request_id: str | None = None,
) -> dict[str, str]:
    hdrs = {
        "X-Actor-Id": str(actor),
        "X-Actor-Roles": ",".join(roles),
        "X-Org-Id": str(org),
        "X-Site-Id": str(site),
    }
    if request_id is not None:
        hdrs["X-Request-Id"] = request_id
    return hdrs


def create_dict(
    owner_session,
    *,
    code: str = "region",
    name: str = "区域",
    org: UUID = ORG_ID,
    site: UUID = SITE_ID,
    created_by: UUID = ADMIN_ID,
):
    from app.seed import seed_dictionary

    row = seed_dictionary(
        owner_session,
        org_id=org,
        site_id=site,
        code=code,
        name=name,
        created_by=created_by,
    )
    owner_session.commit()
    return row


def post_tag(
    client,
    *,
    dict_code: str = DICT_CODE,
    hdrs: dict[str, str] | None = None,
    code: str = "manufacturing",
    name: str = "制造业",
    parent_id: str | None = None,
    **extra,
):
    payload = {"code": code, "name": name}
    if parent_id is not None:
        payload["parent_id"] = parent_id
    payload.update(extra)
    return client.post(
        f"/api/taxonomy/dicts/{dict_code}/tags",
        json=payload,
        headers=hdrs or headers(),
    )


def create_tag(client, **kwargs) -> dict:
    resp = post_tag(client, **kwargs)
    assert resp.status_code == 201, resp.text
    return resp.json()


def history_rows(owner_session, tag_id: UUID) -> list[TaxonomyTagHistory]:
    owner_session.expire_all()
    return list(
        owner_session.execute(
            select(TaxonomyTagHistory)
            .where(TaxonomyTagHistory.tag_id == tag_id)
            .order_by(TaxonomyTagHistory.occurred_at, TaxonomyTagHistory.id)
        )
        .scalars()
        .all()
    )


def audit_rows(owner_session, action: str | None = None) -> list[TaxonomyAuditLog]:
    owner_session.expire_all()
    stmt = select(TaxonomyAuditLog).order_by(TaxonomyAuditLog.occurred_at)
    if action is not None:
        stmt = stmt.where(TaxonomyAuditLog.action == action)
    return list(owner_session.execute(stmt).scalars().all())


def fetch_tag(owner_session, tag_id: UUID) -> TaxonomyTag | None:
    owner_session.expire_all()
    return owner_session.get(TaxonomyTag, tag_id)


def count_rows(owner_session, table: str) -> int:
    owner_session.expire_all()
    return int(owner_session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def review(client, tag_id: str, decision: str = "approve", note: str | None = None, **kwargs):
    payload: dict = {"decision": decision}
    if note is not None:
        payload["note"] = note
    return client.post(
        f"/api/taxonomy/tags/{tag_id}/review",
        json=payload,
        headers=kwargs.get("hdrs") or headers(),
    )
