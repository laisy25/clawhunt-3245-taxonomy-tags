"""历史写入与快照。

历史行与业务写入在**同一事务**里落库：业务回滚则历史一起消失，历史永远不会
记录一件没有发生的事。父级移动会改多行（本节点 + 整棵子树），每个被改动的
标签各写一条，action 分别为 ``parent_changed`` 与 ``path_cascaded``。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from .models import TaxonomyTag, TaxonomyTagHistory


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def tag_snapshot(tag: TaxonomyTag) -> dict[str, Any]:
    """可 JSON 序列化的标签快照（before / after 用）。"""
    return {
        "id": str(tag.id),
        "dict_id": str(tag.dict_id),
        "parent_id": str(tag.parent_id) if tag.parent_id else None,
        "code": tag.code,
        "name": tag.name,
        "definition": tag.definition,
        "aliases": list(tag.aliases or []),
        "sort_order": tag.sort_order,
        "path": tag.path,
        "level": tag.level,
        "status": tag.status,
        "activated_at": _iso(tag.activated_at),
        "reviewed_by": str(tag.reviewed_by) if tag.reviewed_by else None,
        "reviewed_at": _iso(tag.reviewed_at),
        "review_note": tag.review_note,
        "deleted_at": _iso(tag.deleted_at),
    }


def record_history(
    session: Session,
    *,
    tag: TaxonomyTag,
    action: str,
    changed_fields: list[str],
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    actor_id: UUID,
    request_id: str | None,
) -> TaxonomyTagHistory:
    row = TaxonomyTagHistory(
        org_id=tag.org_id,
        site_id=tag.site_id,
        created_by=actor_id,
        updated_by=actor_id,
        tag_id=tag.id,
        action=action,
        changed_fields=changed_fields,
        before=before,
        after=after,
        actor_id=actor_id,
        request_id=request_id,
    )
    session.add(row)
    return row
