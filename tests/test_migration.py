"""迁移：upgrade / downgrade / upgrade / check 全绿，授权与约束真实生效。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

REPO = Path(__file__).resolve().parents[1]
APP_ROLE = "tax3245_app"


def run_alembic(*args: str, dsn: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["TAXONOMY_ADMIN_DSN"] = dsn
    env["TAXONOMY_APP_DB_ROLE"] = APP_ROLE
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_upgrade_downgrade_upgrade_and_check(mig_owner_dsn):
    for args in (("upgrade", "head"), ("downgrade", "-1"), ("upgrade", "head")):
        proc = run_alembic(*args, dsn=mig_owner_dsn)
        assert proc.returncode == 0, f"alembic {' '.join(args)} failed:\n{proc.stdout}\n{proc.stderr}"
    check = run_alembic("check", dsn=mig_owner_dsn)
    assert check.returncode == 0, check.stdout + check.stderr
    assert "No new upgrade operations" in check.stdout


def test_four_tables_and_indexes_exist(owner_session):
    tables = {
        row[0]
        for row in owner_session.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename LIKE 'taxonomy_%'"
            )
        )
    }
    assert tables == {
        "taxonomy_dict",
        "taxonomy_tag",
        "taxonomy_tag_history",
        "taxonomy_audit_log",
    }

    indexes = {
        row[0]
        for row in owner_session.execute(
            text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
        )
    }
    assert {
        "ix_taxonomy_tag_dict_path",
        "ix_taxonomy_tag_parent",
        "ix_taxonomy_tag_history_tag",
        "ix_taxonomy_audit_resource",
    } <= indexes

    constraints = {
        row[0]
        for row in owner_session.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE conname LIKE 'uq_taxonomy%' OR conname LIKE 'ck_taxonomy%'"
            )
        )
    }
    assert "uq_taxonomy_tag_dict_code" in constraints
    assert "uq_taxonomy_dict_org_code" in constraints
    assert "ck_taxonomy_tag_level_positive" in constraints


def test_app_role_privileges(owner_session):
    row = owner_session.execute(
        text(
            "SELECT "
            "  has_table_privilege(:role, 'taxonomy_tag', 'INSERT'),"
            "  has_table_privilege(:role, 'taxonomy_tag', 'UPDATE'),"
            "  has_table_privilege(:role, 'taxonomy_tag_history', 'INSERT'),"
            "  has_table_privilege(:role, 'taxonomy_tag_history', 'UPDATE'),"
            "  has_table_privilege(:role, 'taxonomy_tag_history', 'DELETE'),"
            "  has_table_privilege(:role, 'taxonomy_audit_log', 'INSERT'),"
            "  has_table_privilege(:role, 'taxonomy_audit_log', 'UPDATE'),"
            "  has_table_privilege(:role, 'taxonomy_audit_log', 'DELETE')"
        ),
        {"role": APP_ROLE},
    ).one()
    assert row[0] is True  # tag INSERT
    assert row[1] is True  # tag UPDATE
    assert row[2] is True  # history INSERT
    assert row[3] is False  # history UPDATE：必须被回收
    assert row[4] is False  # history DELETE
    assert row[5] is True  # audit INSERT
    assert row[6] is False  # audit UPDATE
    assert row[7] is False  # audit DELETE


def test_unique_code_constraint_blocks_duplicates(owner_session, seeded_dict):
    owner_session.execute(
        text(
            "INSERT INTO taxonomy_tag "
            "(id, org_id, site_id, created_by, dict_id, code, name, aliases, "
            " sort_order, path, level, status) VALUES "
            "(gen_random_uuid(), :org, :site, :actor, :dict, 'dup', 'Dup', "
            " '{}', 0, '/industry/dup', 1, 'draft')"
        ),
        {
            "org": "11111111-1111-4111-8111-111111111111",
            "site": "22222222-2222-4222-8222-222222222222",
            "actor": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            "dict": str(seeded_dict.id),
        },
    )
    with pytest.raises(IntegrityError):
        owner_session.execute(
            text(
                "INSERT INTO taxonomy_tag "
                "(id, org_id, site_id, created_by, dict_id, code, name, aliases, "
                " sort_order, path, level, status) VALUES "
                "(gen_random_uuid(), :org, :site, :actor, :dict, 'dup', 'Dup2', "
                " '{}', 0, '/industry/dup2', 1, 'draft')"
            ),
            {
                "org": "11111111-1111-4111-8111-111111111111",
                "site": "22222222-2222-4222-8222-222222222222",
                "actor": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "dict": str(seeded_dict.id),
            },
        )
    owner_session.rollback()


def test_level_check_constraint(owner_session, seeded_dict):
    with pytest.raises(IntegrityError):
        owner_session.execute(
            text(
                "INSERT INTO taxonomy_tag "
                "(id, org_id, site_id, created_by, dict_id, code, name, aliases, "
                " sort_order, path, level, status) VALUES "
                "(gen_random_uuid(), :org, :site, :actor, :dict, 'badlevel', 'X', "
                " '{}', 0, '/industry/badlevel', 0, 'draft')"
            ),
            {
                "org": "11111111-1111-4111-8111-111111111111",
                "site": "22222222-2222-4222-8222-222222222222",
                "actor": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "dict": str(seeded_dict.id),
            },
        )
    owner_session.rollback()
