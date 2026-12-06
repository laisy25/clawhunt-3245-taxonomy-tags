#!/usr/bin/env python
"""生成 evidence/ 下的四类证据。

用法（PowerShell）::

    $env:TAXONOMY_APP_DSN = "postgresql+psycopg://tax3245_app@127.0.0.1:5547/tax3245"
    $env:TAXONOMY_ADMIN_DSN = "postgresql+psycopg://tax3245_owner@127.0.0.1:5547/tax3245"
    $env:TAXONOMY_MIG_DSN = "postgresql+psycopg://tax3245_owner@127.0.0.1:5547/tax3245_mig"
    $env:TAXONOMY_APP_DB_ROLE = "tax3245_app"
    python scripts/collect_evidence.py

产出：

* ``evidence/tests.txt``    —— ``python -m pytest`` 的完整输出（含汇总行）
* ``evidence/alembic.txt``  —— upgrade / downgrade / upgrade / check 四步
* ``evidence/live-run.txt`` —— 真实 uvicorn + 真实 HTTP 的端到端回放
* ``evidence/schema.txt``   —— 表、索引、约束、应用角色授权
* ``evidence/openapi.json`` —— 导出的 OpenAPI 文档
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

REPO = Path(__file__).resolve().parents[1]
EVIDENCE = REPO / "evidence"
EVIDENCE.mkdir(exist_ok=True)
sys.path.insert(0, str(REPO))

ORG_ID = UUID("11111111-1111-4111-8111-111111111111")
SITE_ID = UUID("22222222-2222-4222-8222-222222222222")
ADMIN = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
MEMBER = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
BASE_URL = "http://127.0.0.1:8127"
DICT_CODE = "demo_industry"


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} must be set (see README「运行与测试」)")
    return value


def _run(cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd))
    return subprocess.run(
        cmd,
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def collect_tests(env: dict[str, str]) -> None:
    proc = _run([sys.executable, "-m", "pytest"], env)
    (EVIDENCE / "tests.txt").write_text(
        proc.stdout + ("\n[stderr]\n" + proc.stderr if proc.stderr else ""),
        encoding="utf-8",
        newline="\n",
    )
    if proc.returncode != 0:
        raise SystemExit("pytest failed; see evidence/tests.txt")
    print("  tests.txt written")


def collect_alembic(env: dict[str, str]) -> None:
    mig_env = dict(env)
    mig_env["TAXONOMY_ADMIN_DSN"] = _env("TAXONOMY_MIG_DSN")
    chunks: list[str] = []
    steps = (
        ("downgrade", "base"),
        ("upgrade", "head"),
        ("downgrade", "-1"),
        ("upgrade", "head"),
    )
    for step in steps:
        chunks.append(f"=== alembic {' '.join(step)} ===")
        proc = _run([sys.executable, "-m", "alembic", *step], mig_env)
        chunks.append(proc.stdout.strip())
        if proc.stderr.strip():
            chunks.append(proc.stderr.strip())
        chunks.append(f"$ exit={proc.returncode}\n")
        if proc.returncode != 0:
            raise SystemExit(f"alembic {' '.join(step)} failed")
    proc = _run([sys.executable, "-m", "alembic", "check"], mig_env)
    chunks.append("=== alembic check ===")
    chunks.append(proc.stdout.strip())
    if proc.stderr.strip():
        chunks.append(proc.stderr.strip())
    chunks.append(f"$ exit={proc.returncode}")
    (EVIDENCE / "alembic.txt").write_text("\n".join(chunks) + "\n", encoding="utf-8", newline="\n")
    if proc.returncode != 0:
        raise SystemExit("alembic check failed")
    print("  alembic.txt written")


def collect_schema(env: dict[str, str]) -> None:
    engine = create_engine(_env("TAXONOMY_ADMIN_DSN"), future=True)
    insp = inspect(engine)
    out: list[str] = ["== tables and columns =="]
    for table in (
        "taxonomy_dict",
        "taxonomy_tag",
        "taxonomy_tag_history",
        "taxonomy_audit_log",
    ):
        out.append(f"\n[{table}]")
        for col in insp.get_columns(table):
            default = f" default={col['default']!r}" if col.get("default") is not None else ""
            out.append(
                f"  {col['name']:<18} {str(col['type']):<28} "
                f"nullable={col['nullable']}{default}"
            )
        for fk in insp.get_foreign_keys(table):
            out.append(
                f"  FK {fk['constrained_columns']} -> {fk['referred_table']}"
                f"{fk['referred_columns']} ondelete={fk.get('options', {}).get('ondelete')}"
            )
        for uq in insp.get_unique_constraints(table):
            out.append(f"  UNIQUE {uq['name']}: {uq['column_names']}")
        for idx in insp.get_indexes(table):
            out.append(
                f"  INDEX {idx['name']}: {idx['column_names']} unique={idx['unique']}"
            )
    with engine.connect() as conn:
        checks = conn.execute(
            text(
                "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) "
                "FROM pg_constraint WHERE contype = 'c' "
                "AND conrelid::regclass::text LIKE 'taxonomy_%' ORDER BY 1, 2"
            )
        ).all()
        out.append("\n== check constraints ==")
        for table, name, definition in checks:
            out.append(f"  {table}.{name}: {definition}")
        grants = conn.execute(
            text(
                "SELECT table_name, string_agg(privilege_type, ',' ORDER BY privilege_type) "
                "FROM information_schema.role_table_grants "
                "WHERE grantee = :role GROUP BY table_name ORDER BY table_name"
            ),
            {"role": _env("TAXONOMY_APP_DB_ROLE")},
        ).all()
        out.append(f"\n== grants for {_env('TAXONOMY_APP_DB_ROLE')} ==")
        for table, privileges in grants:
            out.append(f"  {table}: {privileges}")
    engine.dispose()
    (EVIDENCE / "schema.txt").write_text(
        "\n".join(out) + "\n", encoding="utf-8", newline="\n"
    )
    print("  schema.txt written")


def collect_openapi(env: dict[str, str]) -> None:
    from app.main import create_app

    spec = create_app().openapi()
    (EVIDENCE / "openapi.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n"
    )
    print("  openapi.json written")


def _reset_demo_dict(admin_dsn: str) -> UUID:
    engine = create_engine(admin_dsn, future=True)
    with engine.begin() as conn:
        dict_id = conn.execute(
            text(
                "SELECT id FROM taxonomy_dict WHERE org_id = :org AND code = :code"
            ),
            {"org": str(ORG_ID), "code": DICT_CODE},
        ).scalar()
        if dict_id is not None:
            conn.execute(
                text(
                    "DELETE FROM taxonomy_tag_history WHERE tag_id IN "
                    "(SELECT id FROM taxonomy_tag WHERE dict_id = :d)"
                ),
                {"d": dict_id},
            )
            conn.execute(
                text("DELETE FROM taxonomy_audit_log WHERE org_id = :org"),
                {"org": str(ORG_ID)},
            )
            conn.execute(
                text("DELETE FROM taxonomy_tag WHERE dict_id = :d"), {"d": dict_id}
            )
            conn.execute(
                text("DELETE FROM taxonomy_dict WHERE id = :d"), {"d": dict_id}
            )
    with Session(engine) as session:
        from app.seed import seed_dictionary

        row = seed_dictionary(
            session,
            org_id=ORG_ID,
            site_id=SITE_ID,
            code=DICT_CODE,
            name="演示行业（虚构）",
            created_by=ADMIN,
            description="live-run 使用的临时字典，运行前会被硬删除重建",
        )
        session.commit()
        dict_id = row.id
    engine.dispose()
    return dict_id


def _wait_ready(client: httpx.Client) -> None:
    deadline = time.time() + 40
    while time.time() < deadline:
        try:
            if client.get("/healthz").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.4)
    raise SystemExit("uvicorn did not become ready")


def run_live_demo(env: dict[str, str]) -> None:
    _reset_demo_dict(_env("TAXONOMY_ADMIN_DSN"))
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port", "8127",
            "--log-level", "warning",
        ],
        cwd=str(REPO),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    lines: list[str] = []
    client = httpx.Client(base_url=BASE_URL, trust_env=False, timeout=20.0)

    def say(line: str) -> None:
        print("  " + line)
        lines.append(line)

    try:
        _wait_ready(client)
        say("GET /healthz -> 200")
        admin = {
            "X-Actor-Id": str(ADMIN),
            "X-Actor-Roles": "knowledge_admin",
            "X-Org-Id": str(ORG_ID),
            "X-Site-Id": str(SITE_ID),
        }
        member = {
            "X-Actor-Id": str(MEMBER),
            "X-Actor-Roles": "member",
            "X-Org-Id": str(ORG_ID),
            "X-Site-Id": str(SITE_ID),
        }

        root = client.post(
            f"/api/taxonomy/dicts/{DICT_CODE}/tags",
            json={"code": "manufacturing", "name": "制造业", "sort_order": 10},
            headers=admin,
        )
        say(f"POST 新建根标签 -> {root.status_code} {root.json()['path']} level={root.json()['level']}")
        root_id = root.json()["id"]

        child = client.post(
            f"/api/taxonomy/dicts/{DICT_CODE}/tags",
            json={
                "code": "auto",
                "name": "汽车零部件",
                "parent_id": root_id,
                "aliases": ["汽配"],
            },
            headers=admin,
        )
        say(f"POST 新建子标签 -> {child.status_code} {child.json()['path']} level={child.json()['level']}")
        child_id = child.json()["id"]

        grand = client.post(
            f"/api/taxonomy/dicts/{DICT_CODE}/tags",
            json={"code": "battery", "name": "动力电池", "parent_id": child_id},
            headers=admin,
        )
        say(f"POST 新建孙标签 -> {grand.status_code} {grand.json()['path']} level={grand.json()['level']}")
        grand_id = grand.json()["id"]

        services = client.post(
            f"/api/taxonomy/dicts/{DICT_CODE}/tags",
            json={"code": "services", "name": "服务"},
            headers=admin,
        )
        services_id = services.json()["id"]

        moved = client.patch(
            f"/api/taxonomy/tags/{child_id}",
            json={"parent_id": services_id},
            headers=admin,
        )
        moved_grand = client.get(f"/api/taxonomy/tags/{grand_id}", headers=admin)
        say(
            "PATCH 改上级 -> "
            f"{moved.status_code} 本节点 {moved.json()['path']} level={moved.json()['level']}；"
            f"子标签 {moved_grand.json()['path']} level={moved_grand.json()['level']}"
        )
        assert moved.json()["path"] == f"/{DICT_CODE}/services/auto"
        assert moved_grand.json()["path"] == f"/{DICT_CODE}/services/auto/battery"
        assert moved_grand.json()["level"] == 3

        cycle = client.patch(
            f"/api/taxonomy/tags/{services_id}",
            json={"parent_id": grand_id},
            headers=admin,
        )
        say(f"PATCH 制造环（父=自己的后代）-> {cycle.status_code} {cycle.json()['detail']['code']}")

        approved = client.post(
            f"/api/taxonomy/tags/{child_id}/review",
            json={"decision": "approve", "note": "live-run 复核"},
            headers=admin,
        )
        say(f"POST 复核生效 -> {approved.status_code} status={approved.json()['status']}")

        blocked = client.delete(f"/api/taxonomy/tags/{child_id}", headers=admin)
        say(
            "DELETE 已生效标签 -> "
            f"{blocked.status_code} {blocked.json()['detail']['code']}"
        )
        assert blocked.status_code == 409

        allowed = client.delete(f"/api/taxonomy/tags/{grand_id}", headers=admin)
        say(f"DELETE 未生效草稿 -> {allowed.status_code}")

        denied = client.post(
            f"/api/taxonomy/dicts/{DICT_CODE}/tags",
            json={"code": "by_member", "name": "越权"},
            headers=member,
        )
        say(
            "POST 普通成员写 -> "
            f"{denied.status_code} {denied.json()['detail']['code']}"
        )
        assert denied.status_code == 403

        unauthenticated = client.post(
            f"/api/taxonomy/dicts/{DICT_CODE}/tags",
            json={"code": "anonymous", "name": "匿名"},
        )
        say(f"POST 无身份头 -> {unauthenticated.status_code}")

        def race(code: str):
            return client.post(
                f"/api/taxonomy/dicts/{DICT_CODE}/tags",
                json={"code": code, "name": "并发"},
                headers=admin,
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(pool.map(race, ["race", "race"]))
        say(f"并发两次 POST 同一 code -> {statuses}（字典行锁串行化）")
        assert statuses == [201, 409]

        hist = client.get(f"/api/taxonomy/tags/{child_id}/history", headers=admin)
        say(
            f"GET 历史 -> {hist.status_code} 共 {len(hist.json())} 条，"
            f"动作 {[row['action'] for row in hist.json()]}"
        )

        listing = client.get(
            f"/api/taxonomy/dicts/{DICT_CODE}/tags", headers=admin
        )
        say(f"GET 列表 -> {listing.status_code} 共 {listing.json()['total']} 个未删除标签")
    finally:
        client.close()
        server.terminate()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=10)

    (EVIDENCE / "live-run.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8", newline="\n"
    )
    print("  live-run.txt written")


def main() -> int:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    _env("TAXONOMY_APP_DSN")
    _env("TAXONOMY_ADMIN_DSN")
    _env("TAXONOMY_APP_DB_ROLE")
    collect_tests(env)
    collect_alembic(env)
    collect_schema(env)
    collect_openapi(env)
    run_live_demo(env)
    print("evidence: done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
