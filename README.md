# 会员空间平台 · 字典与标签中心：标签增删改接口（S2-TAX-002）

交付 PR：<https://github.com/laisy25/clawhunt-3245-taxonomy-tags/pull/1>
仓库：<https://github.com/laisy25/clawhunt-3245-taxonomy-tags>（`main` 为脚手架，实现与测试在 `feature/s2-tax-002` 分支）

标签（tag）的新建、修改、删除三个写接口，外加一个只读列表/详情与一个最小复核
激活接缝。后端为 Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16；
`taxonomy_tag_history` 记录每次改动，审计走统一的审计 SDK 适配层。

## 接口一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/taxonomy/dicts/{dict_code}/tags` | 新建标签，`status=draft`、`activated_at=NULL`，待复核生效 |
| PATCH | `/api/taxonomy/tags/{tag_id}` | 改名称、定义、别名、排序、上级；改上级时本节点与整棵子树的 `path`、`level` 在同一事务内重算 |
| DELETE | `/api/taxonomy/tags/{tag_id}` | 只允许删除**从未生效过**的草稿；已生效过返回 409 |
| POST | `/api/taxonomy/tags/{tag_id}/review` | 最小复核接缝：`approve` 生效，`reject` 保持草稿 |
| GET | `/api/taxonomy/dicts/{dict_code}/tags` | 按 `path` 升序列出标签，默认排除软删除 |
| GET | `/api/taxonomy/tags/{tag_id}` | 标签详情 |
| GET | `/api/taxonomy/tags/{tag_id}/history` | 变更历史（含子树 `path` 重算记录） |

完整字段、错误码与示例见 [`docs/api-taxonomy-tags.md`](docs/api-taxonomy-tags.md)，
运行后也可直接打开 `/docs`（OpenAPI）。

## 目录结构

```
app/                    业务代码
  config.py             环境变量配置（仓库内无 DSN/口令）
  db.py                 引擎与会话
  iam.py                S2-IAM 接口桩（请求头身份）
  permissions.py        写权限判定
  models.py             4 张表的 ORM
  schemas.py            请求/响应校验
  service.py            增删改 + 子树 path/level 重算
  history.py            历史快照写入
  audit.py              审计 SDK 适配层（默认落库 sink）
  routers/tags.py       HTTP 路由
  seed.py               测试用字典种子
alembic/                迁移（3245a1）
tests/                  69 条用例（真实 PostgreSQL）
scripts/bootstrap_db.py 本地建角色/建库/迁移
scripts/collect_evidence.py  生成 evidence/
docs/                   接口文档与范围说明
evidence/               实跑证据
```

## 运行与测试

配置只从环境变量读取，参考 `.env.example`：

```bash
export TAXONOMY_APP_DSN="postgresql+psycopg://tax3245_app@127.0.0.1:5547/tax3245"
export TAXONOMY_ADMIN_DSN="postgresql+psycopg://tax3245_owner@127.0.0.1:5547/tax3245"
export TAXONOMY_MIG_DSN="postgresql+psycopg://tax3245_owner@127.0.0.1:5547/tax3245_mig"
export TAXONOMY_APP_DB_ROLE="tax3245_app"
export TAXONOMY_IAM_MODE="stub"
```

1. 初始化（只需一次；会重建 `tax3245` / `tax3245_mig` 两个库并跑迁移）：

```bash
python -m pip install -r requirements-dev.txt
python scripts/bootstrap_db.py --admin-dsn "postgresql+psycopg://postgres@127.0.0.1:5547/postgres" --reset
```

2. 迁移三步与漂移检查：

```bash
TAXONOMY_ADMIN_DSN="$TAXONOMY_MIG_DSN" python -m alembic upgrade head
TAXONOMY_ADMIN_DSN="$TAXONOMY_MIG_DSN" python -m alembic downgrade -1
TAXONOMY_ADMIN_DSN="$TAXONOMY_MIG_DSN" python -m alembic upgrade head
TAXONOMY_ADMIN_DSN="$TAXONOMY_MIG_DSN" python -m alembic check
```

3. 测试（`tests/conftest.py` 会重置测试库；不想重置就设 `TAXONOMY_TEST_SKIP_BOOTSTRAP=1`）：

```bash
python -m pytest
```

4. 生成全部证据与 HTTP 回放（会临时起 uvicorn，跑完自动停）：

```bash
python scripts/collect_evidence.py
```

## 权限

| 角色 | 写接口 / 复核 | 读接口 |
| --- | --- | --- |
| `knowledge_admin`（知识管理员） | 允许 | 允许 |
| `ops_supervisor`（运营主管） | 允许 | 允许 |
| `member` / `viewer` / `auditor` / 未知角色 | 403 `taxonomy_write_forbidden` | 允许 |
| 无 `X-Actor-Id` | 401 `actor_required` | 401 |

身份来自 S2-IAM 接口桩：`X-Actor-Id`（UUID，必填）、`X-Actor-Roles`（逗号分隔）、
`X-Org-Id` / `X-Site-Id`（可选）、`X-Request-Id`（可选，贯穿历史与审计）。
角色只从请求头读取，数据范围按 `org_id` 收敛：不属于当前组织的标签一律 404，
不泄露存在性。

## path / level 与移动

- `code` 在字典内唯一且不可修改，`path` 由服务端推导：根 `/dict_code/code`、`level=1`；
  子节点 `父.path/code`、`level=父.level+1`。
- `PATCH parent_id` 时在同一事务内：本节点改 `parent_id/path/level`，所有后代按旧前缀
  替换得到新 `path`，`level` 加上层级差；每个被改动的标签各写一条历史
  （本节点 `parent_changed`，后代 `path_cascaded`）。
- 环检测：新上级是自身或自身后代 → 422 `tag_parent_cycle`；跨字典 → 409
  `parent_dict_mismatch`；上级不存在/已删 → 404 `parent_not_found`。
- 同一字典的写操作先对字典行加 `FOR UPDATE`，把并发创建/移动/删除串行化；
  因此 `code` 唯一性判定与子树前缀重写不会被并发穿插，也不需要应用层重试。

## 删除与「从未生效过」

`activated_at IS NULL AND status = 'draft'` 是唯一的可删条件：

| 状态 | DELETE 结果 |
| --- | --- |
| 草稿，从未生效 | 204，写 `deleted_at` 软删除，历史 + 审计各一条 |
| 复核通过、已生效 | 409 `tag_already_activated` |
| 复核被驳回（仍是 draft） | 204（从未生效过，允许删） |
| 仍有未删除子标签 | 409 `tag_has_children` |
| 已软删除 | 404 |

`code` 在字典内永久保留（含软删除记录），避免历史 `path` 重名；需要复用请换 code。

## 历史与审计

- 每次写操作在同一事务里写 `taxonomy_tag_history`（action / changed_fields /
  before / after / actor / request_id）和 `taxonomy_audit_log`（审计 SDK 的落库 sink）。
- 迁移只给应用角色 `SELECT, INSERT` 这两个表的权限，并 `REVOKE UPDATE, DELETE,
  TRUNCATE`；数据库层保证 append-only（`tests/test_migration.py` 用
  `has_table_privilege` 与真实 UPDATE/DELETE 断言）。
- 审计失败即业务回滚：`tests/test_history_audit.py::test_audit_failure_rolls_back_business_change_and_history`
  用注入失败证明不会留下「改了但没审计」的半条记录。

## 依赖与对接点

| 依赖 | 本单做法 | 接真实服务时改哪里 |
| --- | --- | --- |
| S2-IAM 身份/角色/数据范围 | 请求头接口桩 `app/iam.py` | 替换 `resolve_principal()` 为 IAM 客户端调用，返回同一 `Principal` |
| 平台审计 SDK | `app/audit.py` 的 `AuditClient` + DB sink | 实现新的 `AuditSink`（HTTP/消息队列），在 `build_audit_client()` 按环境变量切换 |
| 字典本身（S2-TAX-001） | 只读取 `taxonomy_dict`，测试用 `app/seed.py` 造数 | 由字典工单提供字典表与写接口，本单不改表结构 |
| 复核工作流（后续 S2-TAX 工单） | 只提供 approve / reject 两个动作 | 状态机、复核人分配、超时提醒由复核工单扩展，复用本单权限/历史/审计管线 |

## 证据（本次实跑）

| 文件 | 内容 | 结果 |
| --- | --- | --- |
| `evidence/tests.txt` | `python -m pytest` 全量输出 | `69 passed` |
| `evidence/alembic.txt` | `upgrade head` / `downgrade -1` / `upgrade head` / `check` | 四步 exit 0，`No new upgrade operations detected.` |
| `evidence/live-run.txt` | 真实 uvicorn + 真实 HTTP：建树、改上级、环、复核、409、403、401、并发建标签 | 全部符合预期 |
| `evidence/schema.txt` | 表/列/索引/约束/应用角色授权 | 历史与审计对应用角色只有 SELECT/INSERT |
| `evidence/openapi.json` | OpenAPI 3.1 | 5 个路径 / 8 个操作 |

## 范围与边界

本单只做标签增删改（含最小复核接缝）与配套权限、历史、审计、测试、接口文档；
字典本身的增删改、标签合并/批量导入、知识库文档关联、检索索引、真实 IAM 与审计
服务均不在本单。详见 [`docs/scope.md`](docs/scope.md)。

交付数据全部为虚构示例（如「制造业 / 汽车零部件 / 动力电池」），不含任何真实
个人信息或企业信息，交付物中不出现客户名称。
