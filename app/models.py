"""标签字典的 ORM 模型。

四张表：

* ``taxonomy_dict`` —— 字典（如行业、会员等级）。组织级主数据。
* ``taxonomy_tag`` —— 标签。物化路径 ``path`` + ``level``，code 在字典内唯一且
  不可修改，因此 path 天然唯一；软删除用 ``deleted_at`` 表达。
* ``taxonomy_tag_history`` —— 每次写操作一条，含 changed_fields / before / after；
  应用角色只被授予 SELECT、INSERT（迁移里 REVOKE UPDATE/DELETE/TRUNCATE）。
* ``taxonomy_audit_log`` —— 审计 SDK 的落库 sink，同样 append-only。

业务表统一带 id(UUID)、org_id、site_id、created_at、created_by、updated_at、
deleted_at；金额类字段本单没有。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TAG_STATUSES: tuple[str, ...] = ("draft", "active", "archived")
HISTORY_ACTIONS: tuple[str, ...] = (
    "created",
    "updated",
    "parent_changed",
    "path_cascaded",
    "deleted",
    "activated",
    "review_rejected",
)


class Base(DeclarativeBase):
    pass


def _in_check(column: str, name: str, values: tuple[str, ...]) -> CheckConstraint:
    joined = ", ".join(f"'{value}'" for value in values)
    return CheckConstraint(f"{column} IN ({joined})", name=name)


class BusinessColumns:
    """平台业务表统一列。"""

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TaxonomyDict(BusinessColumns, Base):
    """字典。code 在组织内唯一；本单不提供字典的写接口（S2-TAX-001）。"""

    __tablename__ = "taxonomy_dict"
    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_taxonomy_dict_org_code"),
        CheckConstraint("length(btrim(code)) > 0", name="ck_taxonomy_dict_code_not_blank"),
        Index("ix_taxonomy_dict_org", "org_id"),
    )

    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


class TaxonomyTag(BusinessColumns, Base):
    """标签。``path`` 形如 ``/industry/manufacturing/auto``，``level`` 从 1 起。"""

    __tablename__ = "taxonomy_tag"
    __table_args__ = (
        CheckConstraint("level >= 1", name="ck_taxonomy_tag_level_positive"),
        CheckConstraint(
            "sort_order >= -10000 AND sort_order <= 10000",
            name="ck_taxonomy_tag_sort_order_range",
        ),
        CheckConstraint("path LIKE '/%'", name="ck_taxonomy_tag_path_rooted"),
        _in_check("status", "ck_taxonomy_tag_status", TAG_STATUSES),
        UniqueConstraint("dict_id", "code", name="uq_taxonomy_tag_dict_code"),
        Index("ix_taxonomy_tag_dict_path", "dict_id", "path"),
        Index("ix_taxonomy_tag_parent", "parent_id"),
        Index(
            "ix_taxonomy_tag_org_dict_status",
            "org_id",
            "dict_id",
            "status",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    dict_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("taxonomy_dict.id", ondelete="RESTRICT"),
        nullable=False,
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("taxonomy_tag.id", ondelete="RESTRICT")
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    definition: Mapped[str | None] = mapped_column(Text)
    aliases: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'draft'")
    )
    # 只要曾经生效过就非空 —— 这是「只允许删除从未生效过的草稿」的唯一判据。
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(Text)


class TaxonomyTagHistory(BusinessColumns, Base):
    """标签变更历史，append-only。"""

    __tablename__ = "taxonomy_tag_history"
    __table_args__ = (
        _in_check("action", "ck_taxonomy_tag_history_action", HISTORY_ACTIONS),
        Index("ix_taxonomy_tag_history_tag", "tag_id", "occurred_at"),
        Index("ix_taxonomy_tag_history_org", "org_id", "occurred_at"),
    )

    tag_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("taxonomy_tag.id", ondelete="RESTRICT"),
        nullable=False,
    )
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    changed_fields: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class TaxonomyAuditLog(Base):
    """审计 SDK 的本地落库 sink（append-only，只授 SELECT/INSERT）。"""

    __tablename__ = "taxonomy_audit_log"
    __table_args__ = (
        Index("ix_taxonomy_audit_org_time", "org_id", "occurred_at"),
        Index("ix_taxonomy_audit_resource", "resource_type", "resource_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    request_id: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
