"""测试与演示用的种子数据（全部为虚构字典，不含真实企业/个人信息）。"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from .models import TaxonomyDict


def seed_dictionary(
    session: Session,
    *,
    org_id: UUID,
    site_id: UUID,
    code: str,
    name: str,
    created_by: UUID,
    description: str | None = None,
) -> TaxonomyDict:
    row = TaxonomyDict(
        org_id=org_id,
        site_id=site_id,
        created_by=created_by,
        updated_by=created_by,
        code=code,
        name=name,
        description=description,
    )
    session.add(row)
    session.flush()
    return row
