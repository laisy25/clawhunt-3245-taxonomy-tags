"""字典与标签四张表 + 应用角色授权

Revision ID: 3245a1
Revises:
Create Date: 2026-12-06 11:10:00

* ``taxonomy_dict`` / ``taxonomy_tag`` 是业务表，应用角色获得 SELECT/INSERT/
  UPDATE/DELETE。
* ``taxonomy_tag_history`` / ``taxonomy_audit_log`` 是 append-only，迁移只授予
  SELECT/INSERT，并显式回收 UPDATE/DELETE/TRUNCATE —— 即使应用代码写错也改不了
  历史行。
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "3245a1"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def _app_role() -> str:
    role = (os.environ.get("TAXONOMY_APP_DB_ROLE") or "").strip()
    if not role:
        raise RuntimeError(
            "TAXONOMY_APP_DB_ROLE is required so the migration can grant DML rights"
        )
    if not IDENTIFIER.match(role):
        raise RuntimeError(f"unsafe role name: {role!r}")
    return role


def _grant_app_role(role: str) -> None:
    op.execute(f'GRANT USAGE ON SCHEMA public TO "{role}"')
    op.execute(
        f'GRANT SELECT, INSERT, UPDATE, DELETE ON taxonomy_dict, taxonomy_tag TO "{role}"'
    )
    op.execute(
        f'GRANT SELECT, INSERT ON taxonomy_tag_history, taxonomy_audit_log TO "{role}"'
    )
    # 双保险：历史与审计必须 append-only，不给改/删/清空的能力。
    op.execute(
        f'REVOKE UPDATE, DELETE, TRUNCATE ON taxonomy_tag_history, '
        f'taxonomy_audit_log FROM "{role}"'
    )


def upgrade() -> None:
    op.create_table(
        "taxonomy_audit_log",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.UUID(), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_taxonomy_audit_org_time", "taxonomy_audit_log", ["org_id", "occurred_at"]
    )
    op.create_index(
        "ix_taxonomy_audit_resource",
        "taxonomy_audit_log",
        ["resource_type", "resource_id"],
    )

    op.create_table(
        "taxonomy_dict",
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "length(btrim(code)) > 0", name="ck_taxonomy_dict_code_not_blank"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "code", name="uq_taxonomy_dict_org_code"),
    )
    op.create_index("ix_taxonomy_dict_org", "taxonomy_dict", ["org_id"])

    op.create_table(
        "taxonomy_tag",
        sa.Column("dict_id", sa.UUID(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("definition", sa.Text(), nullable=True),
        sa.Column(
            "aliases",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'draft'"), nullable=False
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.UUID(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("path LIKE '/%'", name="ck_taxonomy_tag_path_rooted"),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'archived')", name="ck_taxonomy_tag_status"
        ),
        sa.CheckConstraint("level >= 1", name="ck_taxonomy_tag_level_positive"),
        sa.CheckConstraint(
            "sort_order >= -10000 AND sort_order <= 10000",
            name="ck_taxonomy_tag_sort_order_range",
        ),
        sa.ForeignKeyConstraint(["dict_id"], ["taxonomy_dict.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["taxonomy_tag.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dict_id", "code", name="uq_taxonomy_tag_dict_code"),
    )
    op.create_index(
        "ix_taxonomy_tag_dict_path", "taxonomy_tag", ["dict_id", "path"]
    )
    op.create_index(
        "ix_taxonomy_tag_org_dict_status",
        "taxonomy_tag",
        ["org_id", "dict_id", "status"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("ix_taxonomy_tag_parent", "taxonomy_tag", ["parent_id"])

    op.create_table(
        "taxonomy_tag_history",
        sa.Column("tag_id", sa.UUID(), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column(
            "changed_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "action IN ('created', 'updated', 'parent_changed', 'path_cascaded', "
            "'deleted', 'activated', 'review_rejected')",
            name="ck_taxonomy_tag_history_action",
        ),
        sa.ForeignKeyConstraint(["tag_id"], ["taxonomy_tag.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_taxonomy_tag_history_tag", "taxonomy_tag_history", ["tag_id", "occurred_at"]
    )
    op.create_index(
        "ix_taxonomy_tag_history_org", "taxonomy_tag_history", ["org_id", "occurred_at"]
    )

    _grant_app_role(_app_role())


def downgrade() -> None:
    op.drop_index("ix_taxonomy_tag_history_org", table_name="taxonomy_tag_history")
    op.drop_index("ix_taxonomy_tag_history_tag", table_name="taxonomy_tag_history")
    op.drop_table("taxonomy_tag_history")
    op.drop_index("ix_taxonomy_tag_parent", table_name="taxonomy_tag")
    op.drop_index(
        "ix_taxonomy_tag_org_dict_status",
        table_name="taxonomy_tag",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index("ix_taxonomy_tag_dict_path", table_name="taxonomy_tag")
    op.drop_table("taxonomy_tag")
    op.drop_index("ix_taxonomy_dict_org", table_name="taxonomy_dict")
    op.drop_table("taxonomy_dict")
    op.drop_index("ix_taxonomy_audit_resource", table_name="taxonomy_audit_log")
    op.drop_index("ix_taxonomy_audit_org_time", table_name="taxonomy_audit_log")
    op.drop_table("taxonomy_audit_log")
