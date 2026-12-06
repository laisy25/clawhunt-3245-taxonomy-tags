# 本单范围与边界（S2-TAX-002）

## 本单交付

标签（tag）的增、删、改三个写接口，以及为了让「已生效过」这一状态可被端到端复现而提供的最小复核激活接缝。

| 接口 | 语义 |
| --- | --- |
| `POST /api/taxonomy/dicts/{dict_code}/tags` | 新建标签，`status=draft`、`activated_at=NULL`，等复核后生效 |
| `PATCH /api/taxonomy/tags/{tag_id}` | 修改名称、定义、别名、排序、上级；改上级时重算本节点与整棵子树的 `path`、`level` |
| `DELETE /api/taxonomy/tags/{tag_id}` | 只允许删除「从未生效过」的草稿；已生效过返回 409 |
| `POST /api/taxonomy/tags/{tag_id}/review` | 最小复核接缝：approve 置为 active 并写 `activated_at`；reject 保持 draft |
| `GET /api/taxonomy/dicts/{dict_code}/tags` | 只读列表，按 path 排序，供工作台/小程序核对 |

复核接缝只为「验收 2：删除已生效过的标签返回 409」提供可复现的生效路径，不扩大本单验收范围；多级审批、复核人分配、超时提醒由 S2-TAX 复核工单承接。该接缝已含在报价内，不另计价。

## 不在本单范围

- 复核工作流的状态机细分（多级审批、复核人分配、超时提醒）由 S2-TAX 复核工单承接；本单只保留 approve / reject 两个最小动作，且与增删改共用同一套权限、历史、审计管线。
- 标签合并、批量导入导出、字典本身的增删改（S2-TAX-001）。
- 知识库文档与标签的关联、检索侧 trigram/向量索引（知识库工单）。
- 真实 S2-IAM 服务：本单按任务书允许先用接口桩（`X-Actor-Id` / `X-Actor-Roles` / `X-Org-Id` / `X-Site-Id`），对接点见 README「依赖与对接点」。

## 验收对应关系

| 验收原文 | 落点 |
| --- | --- |
| 修改上级后本标签及其子标签的 path 都被更新 | `tests/test_tag_move.py::test_move_subtree_rewrites_path_and_level` 等 4 条 |
| 删除已生效过的标签返回 409 | `tests/test_tag_delete.py::test_delete_activated_tag_returns_409` |
| 非授权角色调用写接口返回 403 | `tests/test_permissions.py` 三组用例 |
