"""请求/响应模型。

校验口径写在 pydantic 层：非法输入统一 422，且由 ``install_error_handlers``
收敛成 ``{"detail": {"code": "invalid_request", ...}}``。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")


def _clean_aliases(values: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        value = raw.strip()
        if not value:
            continue
        if len(value) > 64:
            raise ValueError("单个别名不能超过 64 个字符")
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(value)
    return cleaned


class TagCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    definition: str | None = Field(default=None, max_length=2000)
    aliases: list[str] = Field(default_factory=list)
    parent_id: UUID | None = None
    sort_order: int = Field(default=0, ge=-10000, le=10000)

    @field_validator("code")
    @classmethod
    def _validate_code(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not CODE_PATTERN.match(normalized):
            raise ValueError("code 只能是小写字母开头、由 a-z0-9_- 组成的 2–64 位字符串")
        return normalized

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("name 不能为空白")
        return normalized

    @field_validator("definition")
    @classmethod
    def _validate_definition(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @field_validator("aliases")
    @classmethod
    def _validate_aliases(cls, values: list[str]) -> list[str]:
        if len(values) > 20:
            raise ValueError("aliases 最多 20 个")
        return _clean_aliases(values)


class TagUpdate(BaseModel):
    """字段全部可选；``parent_id: null`` 表示移到根，省略表示不改。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=128)
    definition: str | None = Field(default=None, max_length=2000)
    aliases: list[str] | None = None
    sort_order: int | None = Field(default=None, ge=-10000, le=10000)
    parent_id: UUID | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("name 不能为空白")
        return normalized

    @field_validator("definition")
    @classmethod
    def _validate_definition(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @field_validator("aliases")
    @classmethod
    def _validate_aliases(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        if len(values) > 20:
            raise ValueError("aliases 最多 20 个")
        return _clean_aliases(values)


class TagReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(pattern="^(approve|reject)$")
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def _validate_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class TagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dict_id: UUID
    parent_id: UUID | None
    code: str
    name: str
    definition: str | None
    aliases: list[str]
    sort_order: int
    path: str
    level: int
    status: str
    activated_at: datetime | None
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    review_note: str | None
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    updated_by: UUID | None
    deleted_at: datetime | None


class TagListOut(BaseModel):
    items: list[TagOut]
    total: int


class HistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tag_id: UUID
    action: str
    changed_fields: list[Any]
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    actor_id: UUID
    request_id: str | None
    occurred_at: datetime


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action: str
    resource_type: str
    resource_id: UUID | None
    payload: dict[str, Any]
    request_id: str | None
    occurred_at: datetime
