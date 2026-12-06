# 标签增删改接口文档（S2-TAX-002）

Base path：`/api/taxonomy`。所有响应为 JSON；失败统一为
`{"detail": {"code", "message", "details"}}`。

## 身份与权限

| 请求头 | 必填 | 说明 |
| --- | --- | --- |
| `X-Actor-Id` | 是 | 操作人 UUID；缺失 401 `actor_required`，格式错 401 `invalid_actor` |
| `X-Actor-Roles` | 否 | 逗号分隔角色，默认 `member`；写接口需要 `knowledge_admin` 或 `ops_supervisor` |
| `X-Org-Id` | 否 | 组织 UUID，缺省用服务端默认值；数据范围按它收敛 |
| `X-Site-Id` | 否 | 站点 UUID，记录到业务行，不参与标签过滤 |
| `X-Request-Id` | 否 | 链路号；响应回显，并写入历史与审计 |

写接口角色不匹配 → 403 `taxonomy_write_forbidden`；跨组织访问 → 404（不泄露存在性）。

## 数据模型

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | 主键 |
| `dict_id` | UUID | 所属字典 |
| `parent_id` | UUID \| null | 上级；null 为根 |
| `code` | string | 字典内唯一、不可修改；`^[a-z][a-z0-9_-]{1,63}$` |
| `name` | string | 1–128 字符，去首尾空白 |
| `definition` | string \| null | 定义，≤2000 字符 |
| `aliases` | string[] | 别名，≤20 个、每个 ≤64 字符，去重（忽略大小写） |
| `sort_order` | int | -10000..10000，同级排序用 |
| `path` | string | 物化路径，如 `/industry/manufacturing/auto` |
| `level` | int | 层级，根为 1 |
| `status` | enum | `draft` / `active` / `archived` |
| `activated_at` | datetime \| null | 首次生效时间；非空即「已生效过」 |
| `reviewed_by` / `reviewed_at` / `review_note` | | 复核信息 |
| `created_at` / `created_by` / `updated_at` / `updated_by` / `deleted_at` | | 统一业务列 |

## POST /dicts/{dict_code}/tags

新建标签，服务端固定 `status=draft`、`activated_at=NULL`，等复核后生效。

请求：

```json
{
  "code": "manufacturing",
  "name": "制造业",
  "definition": "离散制造与流程制造",
  "aliases": ["工业"],
  "parent_id": null,
  "sort_order": 10
}
```

响应 `201`：

```json
{
  "id": "0f1c…",
  "dict_id": "8a2d…",
  "parent_id": null,
  "code": "manufacturing",
  "name": "制造业",
  "definition": "离散制造与流程制造",
  "aliases": ["工业"],
  "sort_order": 10,
  "path": "/industry/manufacturing",
  "level": 1,
  "status": "draft",
  "activated_at": null,
  "reviewed_by": null,
  "reviewed_at": null,
  "review_note": null,
  "created_at": "2026-12-06T03:12:34.567890+00:00",
  "created_by": "aaaa…",
  "updated_at": "2026-12-06T03:12:34.567890+00:00",
  "updated_by": "aaaa…",
  "deleted_at": null
}
```

失败：422 校验（code 格式、name 空白、未知字段）、404 `dict_not_found` /
`parent_not_found`、409 `parent_dict_mismatch` / `tag_code_conflict`。

## PATCH /tags/{tag_id}

只修改传了的字段；`parent_id: null` 表示移到根，省略表示不改；`definition: null`
表示清空。`code` 不可修改（未知字段 `status`/`code` 等返回 422）。

请求：

```json
{ "name": "制造业（新）", "aliases": ["工业", "制造"], "parent_id": "…" }
```

行为：

- 改上级时，本节点 `parent_id/path/level` 与所有后代 `path/level` 在同一事务内重算；
  后代按旧前缀替换，`level` 加上层级差。
- 每改动一个标签写一条历史：本节点 `parent_changed`（含 `parent_id/path/level`
  及同次改动的其它字段），后代 `path_cascaded`（只含 `path/level`）。
- 没有实际变化时返回 200 且**不写**历史/审计（幂等 PATCH）。
- 新上级是自身/后代 → 422 `tag_parent_cycle`；跨字典 → 409 `parent_dict_mismatch`；
  上级不存在 → 404 `parent_not_found`；空 body 或全 null → 422 `empty_patch`。

响应 `200`：更新后的标签对象（同 POST 结构）。

## DELETE /tags/{tag_id}

只允许删除**从未生效过**的草稿（`activated_at IS NULL AND status='draft'`）。

- 成功：`204`，写 `deleted_at` 软删除，历史 action=`deleted`，审计
  `taxonomy.tag.deleted`。
- 已生效过：`409` `tag_already_activated`（`details.activated_at` 给出首次生效时间）。
- 仍有未删除子标签：`409` `tag_has_children`。
- 已删除/不存在/跨组织：`404` `tag_not_found`。

## POST /tags/{tag_id}/review

复核接缝。请求 `{"decision": "approve" | "reject", "note": "…"}`。

- `approve`：`status=active`、`activated_at=now`，历史 action=`activated`，
  审计 `taxonomy.tag.activated`。
- `reject`：仍是 `draft`、`activated_at` 保持 null，历史 action=`review_rejected`，
  该标签之后仍可删除。
- 非草稿复核：`409` `tag_not_draft`；`decision` 非法：`422 invalid_request`。

## GET /dicts/{dict_code}/tags

查询参数：`include_deleted=false`、`status=draft|active|archived`、`parent_id=<uuid>`。
返回 `{"items": [...], "total": n}`，按 `path` 升序（等价于树的前序），默认排除软删除。

## GET /tags/{tag_id} 与 /tags/{tag_id}/history

详情返回标签对象；历史返回数组，按 `occurred_at` 升序，元素字段：
`id / tag_id / action / changed_fields / before / after / actor_id / request_id /
occurred_at`。`before` 为 null 表示创建。

## 错误码总表

| HTTP | code | 场景 |
| --- | --- | --- |
| 401 | `actor_required` / `invalid_actor` | 缺身份头 / 身份头不是 UUID |
| 403 | `taxonomy_write_forbidden` | 角色不是知识管理员或运营主管 |
| 404 | `dict_not_found` / `tag_not_found` / `parent_not_found` | 字典、标签、上级不存在或跨组织 |
| 409 | `tag_code_conflict` / `parent_dict_mismatch` / `tag_already_activated` / `tag_not_draft` / `tag_has_children` | 冲突 |
| 422 | `invalid_request` / `empty_patch` / `tag_parent_cycle` | 参数校验、空 PATCH、父级成环 |
| 500 | `internal_error` | 未预期错误 |

## 并发与一致性

同一字典的写操作先对 `taxonomy_dict` 行加 `FOR UPDATE`，因此同一字典内的并发
新建/移动/删除是串行的：并发两次创建同一 `code` 会得到 `201` + `409`，不会出现
两条相同 path 的记录。历史与审计与业务同事务提交，失败一起回滚。

## 迁移

`alembic/versions/3245a1_taxonomy_tag_crud.py` 创建 4 张表、索引、约束，并授予
应用角色：业务表 `SELECT/INSERT/UPDATE/DELETE`，`taxonomy_tag_history` 与
`taxonomy_audit_log` 只有 `SELECT/INSERT`（显式回收 UPDATE/DELETE/TRUNCATE）。
