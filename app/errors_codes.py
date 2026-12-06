"""稳定错误码清单（写进接口文档，供调用方分支）。"""

from __future__ import annotations

CODES: dict[str, str] = {
    "actor_required": "缺少 X-Actor-Id，或身份头无法解析（401）",
    "invalid_actor": "X-Actor-Id 不是 UUID（401）",
    "invalid_request": "请求体/路径参数校验失败（422）",
    "taxonomy_write_forbidden": "角色不在知识管理员/运营主管之内（403）",
    "dict_not_found": "字典不存在或不属于当前组织（404）",
    "tag_not_found": "标签不存在、已删除或不属于当前组织（404）",
    "parent_not_found": "上级标签不存在或已删除（404）",
    "parent_dict_mismatch": "上级标签不属于同一字典（409）",
    "tag_code_conflict": "同一字典内 code 已被占用（含软删除记录）（409）",
    "tag_parent_cycle": "新上级是自身或自身后代，会形成环（422）",
    "tag_already_activated": "标签已生效过，禁止删除（409）",
    "tag_not_draft": "标签不是草稿状态，不能执行该动作（409）",
    "tag_has_children": "标签下仍有未删除的子标签，禁止删除（409）",
    "empty_patch": "PATCH 未提供任何可修改字段（422）",
    "invalid_status": "标签状态不允许该动作（409）",
    "internal_error": "未预期错误（500）",
}
