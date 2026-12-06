"""标签增删改的业务实现。

三条不变量：

1. **path/level 由服务端推导**：根节点 path = ``/{dict_code}/{code}``、level = 1；
   子节点 path = 父 path + ``/{code}``、level = 父 level + 1。改上级时整棵子树重算。
2. **同字典写操作串行**：每次写先对本字典行加 ``FOR UPDATE``，把同一字典内的并发
   新建/移动/删除串行化；这样「code 唯一性判定 → 落库」与「子树前缀重写」不会
   互相穿插，也不需要应用层重试。
3. **历史与审计同事务**：业务提交前写入 ``taxonomy_tag_history`` 与
   ``taxonomy_audit_log``，回滚则一起消失。
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .audit import build_audit_client
from .errors import Conflict, NotFound, Unprocessable
from .history import record_history, tag_snapshot
from .iam import Principal
from .models import TAG_STATUSES, TaxonomyDict, TaxonomyTag, TaxonomyTagHistory
from .schemas import TagCreate, TagReview, TagUpdate

CREATED_FIELDS = [
    "code",
    "name",
    "definition",
    "aliases",
    "sort_order",
    "parent_id",
    "path",
    "level",
    "status",
]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _get_dict(
    session: Session,
    principal: Principal,
    dict_code: str,
    *,
    for_update: bool = False,
) -> TaxonomyDict:
    stmt = (
        select(TaxonomyDict)
        .where(TaxonomyDict.org_id == principal.org_id)
        .where(TaxonomyDict.code == dict_code)
        .where(TaxonomyDict.deleted_at.is_(None))
    )
    if for_update:
        stmt = stmt.with_for_update()
    row = session.execute(stmt).scalar_one_or_none()
    if row is None:
        raise NotFound(
            f"字典 {dict_code!r} 不存在或不属于当前组织",
            code="dict_not_found",
            details={"dict_code": dict_code},
        )
    return row


def _lock_dict(session: Session, dict_id: UUID) -> None:
    session.execute(
        select(TaxonomyDict.id).where(TaxonomyDict.id == dict_id).with_for_update()
    ).first()


def _get_tag(
    session: Session,
    principal: Principal,
    tag_id: UUID,
    *,
    for_update: bool = False,
) -> TaxonomyTag:
    stmt = (
        select(TaxonomyTag)
        .where(TaxonomyTag.id == tag_id)
        .where(TaxonomyTag.org_id == principal.org_id)
        .where(TaxonomyTag.deleted_at.is_(None))
    )
    if for_update:
        # populate_existing：加锁重读，避免沿用加锁前的旧快照
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    tag = session.execute(stmt).scalar_one_or_none()
    if tag is None:
        raise NotFound(
            "标签不存在、已删除或不属于当前组织",
            code="tag_not_found",
            details={"tag_id": str(tag_id)},
        )
    return tag


def _find_parent(
    session: Session, principal: Principal, parent_id: UUID
) -> TaxonomyTag:
    parent = session.execute(
        select(TaxonomyTag)
        .where(TaxonomyTag.id == parent_id)
        .where(TaxonomyTag.org_id == principal.org_id)
        .where(TaxonomyTag.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if parent is None:
        raise NotFound(
            "上级标签不存在或已删除",
            code="parent_not_found",
            details={"parent_id": str(parent_id)},
        )
    return parent


def _root_path(dict_code: str, code: str) -> str:
    return f"/{dict_code}/{code}"


def _write_audit(
    session: Session,
    principal: Principal,
    *,
    action: str,
    tag: TaxonomyTag,
    payload: dict,
    request_id: str | None,
) -> None:
    build_audit_client(session).record(
        action=action,
        actor_id=principal.actor_id,
        org_id=tag.org_id,
        site_id=tag.site_id,
        resource_type="taxonomy_tag",
        resource_id=tag.id,
        payload=payload,
        request_id=request_id,
    )


def _dict_id_for_write(
    session: Session, principal: Principal, tag_id: UUID
) -> UUID:
    """不加锁读出 dict_id，用于随后按固定顺序加锁（字典行 → 标签行）。"""
    dict_id = session.execute(
        select(TaxonomyTag.dict_id)
        .where(TaxonomyTag.id == tag_id)
        .where(TaxonomyTag.org_id == principal.org_id)
        .where(TaxonomyTag.deleted_at.is_(None))
    ).scalar_one_or_none()
    if dict_id is None:
        raise NotFound(
            "标签不存在、已删除或不属于当前组织",
            code="tag_not_found",
            details={"tag_id": str(tag_id)},
        )
    return dict_id


def create_tag(
    session: Session,
    principal: Principal,
    dict_code: str,
    payload: TagCreate,
    *,
    request_id: str | None = None,
) -> TaxonomyTag:
    dict_row = _get_dict(session, principal, dict_code, for_update=True)

    parent: TaxonomyTag | None = None
    if payload.parent_id is not None:
        parent = _find_parent(session, principal, payload.parent_id)
        if parent.dict_id != dict_row.id:
            raise Conflict(
                "上级标签不属于同一个字典",
                code="parent_dict_mismatch",
                details={
                    "parent_id": str(parent.id),
                    "parent_dict_id": str(parent.dict_id),
                    "dict_id": str(dict_row.id),
                },
            )

    duplicate = session.execute(
        select(TaxonomyTag.id).where(
            TaxonomyTag.dict_id == dict_row.id, TaxonomyTag.code == payload.code
        )
    ).first()
    if duplicate is not None:
        raise Conflict(
            "同一字典内该 code 已被占用（软删除的标签也保留 code）",
            code="tag_code_conflict",
            details={"dict_code": dict_code, "code": payload.code},
        )

    tag = TaxonomyTag(
        org_id=principal.org_id,
        site_id=principal.site_id,
        created_by=principal.actor_id,
        updated_by=principal.actor_id,
        dict_id=dict_row.id,
        parent_id=parent.id if parent else None,
        code=payload.code,
        name=payload.name,
        definition=payload.definition,
        aliases=payload.aliases,
        sort_order=payload.sort_order,
        path=(
            f"{parent.path}/{payload.code}"
            if parent
            else _root_path(dict_row.code, payload.code)
        ),
        level=(parent.level + 1) if parent else 1,
        status="draft",
        activated_at=None,
    )
    session.add(tag)
    try:
        session.flush()
    except IntegrityError:
        # 兜底：唯一约束是最后一道防线（正常路径已被字典行锁拦下）
        session.rollback()
        raise Conflict(
            "同一字典内该 code 已被占用",
            code="tag_code_conflict",
            details={"dict_code": dict_code, "code": payload.code},
        ) from None

    record_history(
        session,
        tag=tag,
        action="created",
        changed_fields=CREATED_FIELDS,
        before=None,
        after=tag_snapshot(tag),
        actor_id=principal.actor_id,
        request_id=request_id,
    )
    _write_audit(
        session,
        principal,
        action="taxonomy.tag.created",
        tag=tag,
        payload={
            "dict_code": dict_code,
            "code": tag.code,
            "path": tag.path,
            "level": tag.level,
            "status": tag.status,
        },
        request_id=request_id,
    )
    session.commit()
    session.refresh(tag)
    return tag


def update_tag(
    session: Session,
    principal: Principal,
    tag_id: UUID,
    payload: TagUpdate,
    *,
    request_id: str | None = None,
) -> TaxonomyTag:
    dict_id = _dict_id_for_write(session, principal, tag_id)
    _lock_dict(session, dict_id)
    tag = _get_tag(session, principal, tag_id, for_update=True)

    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise Unprocessable(
            "PATCH 至少需要一个可修改字段（name/definition/aliases/sort_order/parent_id）",
            code="empty_patch",
        )
    for field in ("name", "aliases", "sort_order"):
        if field in data and data[field] is None:
            raise Unprocessable(
                f"{field} 不能为 null",
                code="invalid_request",
                details={"field": field},
            )

    before_snapshot = tag_snapshot(tag)
    changed_fields: list[str] = []
    parent_changed = "parent_id" in data and data["parent_id"] != tag.parent_id
    descendants: list[TaxonomyTag] = []
    descendant_before: list[dict] = []
    new_path = tag.path
    new_level = tag.level
    parent: TaxonomyTag | None = None

    if parent_changed and data["parent_id"] is not None:
        parent = _find_parent(session, principal, data["parent_id"])
        if parent.dict_id != tag.dict_id:
            raise Conflict(
                "新上级不属于同一个字典",
                code="parent_dict_mismatch",
                details={
                    "parent_id": str(parent.id),
                    "parent_dict_id": str(parent.dict_id),
                    "dict_id": str(tag.dict_id),
                },
            )
        if parent.id == tag.id or parent.path.startswith(tag.path + "/"):
            raise Unprocessable(
                "新上级是自身或自身后代，会形成环",
                code="tag_parent_cycle",
                details={
                    "tag_id": str(tag.id),
                    "tag_path": tag.path,
                    "parent_path": parent.path,
                },
            )

    if "name" in data and data["name"] != tag.name:
        tag.name = data["name"]
        changed_fields.append("name")
    if "definition" in data and data["definition"] != tag.definition:
        tag.definition = data["definition"]
        changed_fields.append("definition")
    if "aliases" in data and list(data["aliases"]) != list(tag.aliases or []):
        tag.aliases = list(data["aliases"])
        changed_fields.append("aliases")
    if "sort_order" in data and data["sort_order"] != tag.sort_order:
        tag.sort_order = data["sort_order"]
        changed_fields.append("sort_order")

    now = _utcnow()

    if parent_changed:
        dict_row = session.get(TaxonomyDict, tag.dict_id)
        if dict_row is None:  # pragma: no cover - 外键保证不会发生
            raise NotFound("字典不存在", code="dict_not_found")
        old_path, old_level = tag.path, tag.level
        new_path = (
            f"{parent.path}/{tag.code}"
            if parent
            else _root_path(dict_row.code, tag.code)
        )
        new_level = (parent.level + 1) if parent else 1
        delta = new_level - old_level

        descendants = list(
            session.execute(
                select(TaxonomyTag)
                .where(TaxonomyTag.dict_id == tag.dict_id)
                .where(TaxonomyTag.path.like(f"{old_path}/%"))
                .where(TaxonomyTag.deleted_at.is_(None))
                .order_by(TaxonomyTag.path)
                .execution_options(populate_existing=True)
            )
            .scalars()
            .all()
        )
        descendant_before = [
            {"id": str(d.id), "path": d.path, "level": d.level} for d in descendants
        ]

        tag.parent_id = parent.id if parent else None
        tag.path = new_path
        tag.level = new_level
        tag.updated_at = now
        tag.updated_by = principal.actor_id

        for child in descendants:
            child.path = new_path + child.path[len(old_path) :]
            child.level = child.level + delta
            child.updated_at = now
            child.updated_by = principal.actor_id

        changed_fields.extend(["parent_id", "path", "level"])

        record_history(
            session,
            tag=tag,
            action="parent_changed",
            changed_fields=sorted(set(changed_fields)),
            before=before_snapshot,
            after=tag_snapshot(tag),
            actor_id=principal.actor_id,
            request_id=request_id,
        )
        for before_row, child in zip(descendant_before, descendants):
            record_history(
                session,
                tag=child,
                action="path_cascaded",
                changed_fields=["path", "level"],
                before=before_row,
                after={"id": str(child.id), "path": child.path, "level": child.level},
                actor_id=principal.actor_id,
                request_id=request_id,
            )
    elif changed_fields:
        tag.updated_at = now
        tag.updated_by = principal.actor_id
        record_history(
            session,
            tag=tag,
            action="updated",
            changed_fields=sorted(changed_fields),
            before=before_snapshot,
            after=tag_snapshot(tag),
            actor_id=principal.actor_id,
            request_id=request_id,
        )
    else:
        # 没有实际变化：不写历史、不写审计（幂等 PATCH）
        return tag

    try:
        session.flush()
    except IntegrityError:  # pragma: no cover - 正常路径不会触发
        session.rollback()
        raise Conflict("标签写入冲突，请重试", code="tag_write_conflict") from None

    _write_audit(
        session,
        principal,
        action=(
            "taxonomy.tag.parent_changed" if parent_changed else "taxonomy.tag.updated"
        ),
        tag=tag,
        payload={
            "changed_fields": sorted(set(changed_fields)),
            "path": tag.path,
            "level": tag.level,
            "status": tag.status,
            "affected_descendants": len(descendants),
        },
        request_id=request_id,
    )
    session.commit()
    session.refresh(tag)
    return tag


def delete_tag(
    session: Session,
    principal: Principal,
    tag_id: UUID,
    *,
    request_id: str | None = None,
) -> None:
    dict_id = _dict_id_for_write(session, principal, tag_id)
    _lock_dict(session, dict_id)
    tag = _get_tag(session, principal, tag_id, for_update=True)

    if tag.activated_at is not None:
        raise Conflict(
            "标签已生效过，不能删除；只能由后续工单做归档",
            code="tag_already_activated",
            details={
                "tag_id": str(tag.id),
                "status": tag.status,
                "activated_at": tag.activated_at.isoformat(),
            },
        )
    if tag.status != "draft":
        raise Conflict(
            "只有草稿标签可以删除",
            code="tag_not_draft",
            details={"tag_id": str(tag.id), "status": tag.status},
        )

    child_count = session.execute(
        select(TaxonomyTag.id)
        .where(TaxonomyTag.parent_id == tag.id)
        .where(TaxonomyTag.deleted_at.is_(None))
        .limit(1)
    ).first()
    if child_count is not None:
        raise Conflict(
            "标签下仍有未删除的子标签，禁止删除",
            code="tag_has_children",
            details={"tag_id": str(tag.id), "path": tag.path},
        )

    before_snapshot = tag_snapshot(tag)
    now = _utcnow()
    tag.deleted_at = now
    tag.updated_at = now
    tag.updated_by = principal.actor_id

    record_history(
        session,
        tag=tag,
        action="deleted",
        changed_fields=["deleted_at"],
        before=before_snapshot,
        after=tag_snapshot(tag),
        actor_id=principal.actor_id,
        request_id=request_id,
    )
    _write_audit(
        session,
        principal,
        action="taxonomy.tag.deleted",
        tag=tag,
        payload={
            "code": tag.code,
            "path": tag.path,
            "status_before": before_snapshot["status"],
            "activated_at": before_snapshot["activated_at"],
        },
        request_id=request_id,
    )
    session.flush()
    session.commit()


def review_tag(
    session: Session,
    principal: Principal,
    tag_id: UUID,
    payload: TagReview,
    *,
    request_id: str | None = None,
) -> TaxonomyTag:
    """最小复核接缝：approve 才让标签生效；reject 保持 draft（仍可删除）。"""

    dict_id = _dict_id_for_write(session, principal, tag_id)
    _lock_dict(session, dict_id)
    tag = _get_tag(session, principal, tag_id, for_update=True)

    if tag.status != "draft":
        raise Conflict(
            "只有草稿标签可以复核",
            code="tag_not_draft",
            details={"tag_id": str(tag.id), "status": tag.status},
        )

    before_snapshot = tag_snapshot(tag)
    now = _utcnow()
    tag.reviewed_by = principal.actor_id
    tag.reviewed_at = now
    tag.review_note = payload.note
    tag.updated_at = now
    tag.updated_by = principal.actor_id

    if payload.decision == "approve":
        tag.status = "active"
        tag.activated_at = now
        action = "activated"
        audit_action = "taxonomy.tag.activated"
        changed = ["status", "activated_at", "reviewed_by", "reviewed_at", "review_note"]
    else:
        action = "review_rejected"
        audit_action = "taxonomy.tag.review_rejected"
        changed = ["reviewed_by", "reviewed_at", "review_note"]

    record_history(
        session,
        tag=tag,
        action=action,
        changed_fields=changed,
        before=before_snapshot,
        after=tag_snapshot(tag),
        actor_id=principal.actor_id,
        request_id=request_id,
    )
    _write_audit(
        session,
        principal,
        action=audit_action,
        tag=tag,
        payload={
            "decision": payload.decision,
            "status": tag.status,
            "activated_at": (
                tag.activated_at.isoformat() if tag.activated_at else None
            ),
            "note": payload.note,
        },
        request_id=request_id,
    )
    session.flush()
    session.commit()
    session.refresh(tag)
    return tag


def get_tag(session: Session, principal: Principal, tag_id: UUID) -> TaxonomyTag:
    return _get_tag(session, principal, tag_id)


def list_tags(
    session: Session,
    principal: Principal,
    dict_code: str,
    *,
    include_deleted: bool = False,
    status: str | None = None,
    parent_id: UUID | None = None,
) -> list[TaxonomyTag]:
    if status is not None and status not in TAG_STATUSES:
        raise Unprocessable(
            f"status 只能是 {', '.join(TAG_STATUSES)}",
            code="invalid_request",
            details={"status": status},
        )
    dict_row = _get_dict(session, principal, dict_code)
    stmt = (
        select(TaxonomyTag)
        .where(TaxonomyTag.dict_id == dict_row.id)
        .where(TaxonomyTag.org_id == principal.org_id)
    )
    if not include_deleted:
        stmt = stmt.where(TaxonomyTag.deleted_at.is_(None))
    if status is not None:
        stmt = stmt.where(TaxonomyTag.status == status)
    if parent_id is not None:
        stmt = stmt.where(TaxonomyTag.parent_id == parent_id)
    stmt = stmt.order_by(TaxonomyTag.path)
    return list(session.execute(stmt).scalars().all())


def list_history(
    session: Session, principal: Principal, tag_id: UUID
) -> list[TaxonomyTagHistory]:
    exists = session.execute(
        select(TaxonomyTag.id)
        .where(TaxonomyTag.id == tag_id)
        .where(TaxonomyTag.org_id == principal.org_id)
    ).first()
    if exists is None:
        raise NotFound(
            "标签不存在或不属于当前组织",
            code="tag_not_found",
            details={"tag_id": str(tag_id)},
        )
    return list(
        session.execute(
            select(TaxonomyTagHistory)
            .where(TaxonomyTagHistory.tag_id == tag_id)
            .order_by(TaxonomyTagHistory.occurred_at, TaxonomyTagHistory.id)
        )
        .scalars()
        .all()
    )
