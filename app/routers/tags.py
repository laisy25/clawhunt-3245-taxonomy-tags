"""标签字典 HTTP 路由（S2-TAX-002）。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from .. import service
from ..db import get_db
from ..iam import Principal, get_principal, request_id
from ..permissions import ensure_can_write
from ..schemas import (
    HistoryOut,
    TagCreate,
    TagListOut,
    TagOut,
    TagReview,
    TagUpdate,
)

router = APIRouter(prefix="/api/taxonomy", tags=["taxonomy"])


@router.post(
    "/dicts/{dict_code}/tags",
    response_model=TagOut,
    status_code=status.HTTP_201_CREATED,
    summary="新建标签（draft，待复核生效）",
)
def create_tag(
    dict_code: str,
    payload: TagCreate,
    request: Request,
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_db),
) -> TagOut:
    ensure_can_write(principal)
    return service.create_tag(
        session,
        principal,
        dict_code,
        payload,
        request_id=request_id(request),
    )


@router.get(
    "/dicts/{dict_code}/tags",
    response_model=TagListOut,
    summary="按字典列出标签（path 升序，默认排除软删除）",
)
def list_tags(
    dict_code: str,
    include_deleted: bool = Query(default=False),
    status_filter: str | None = Query(default=None, alias="status"),
    parent_id: UUID | None = Query(default=None),
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_db),
) -> TagListOut:
    rows = service.list_tags(
        session,
        principal,
        dict_code,
        include_deleted=include_deleted,
        status=status_filter,
        parent_id=parent_id,
    )
    return TagListOut(items=rows, total=len(rows))


@router.get("/tags/{tag_id}", response_model=TagOut, summary="读取标签")
def get_tag(
    tag_id: UUID,
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_db),
) -> TagOut:
    return service.get_tag(session, principal, tag_id)


@router.patch(
    "/tags/{tag_id}",
    response_model=TagOut,
    summary="修改标签；改上级时整棵子树的 path/level 一起重算",
)
def update_tag(
    tag_id: UUID,
    payload: TagUpdate,
    request: Request,
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_db),
) -> TagOut:
    ensure_can_write(principal)
    return service.update_tag(
        session,
        principal,
        tag_id,
        payload,
        request_id=request_id(request),
    )


@router.delete(
    "/tags/{tag_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除从未生效过的草稿标签（已生效过返回 409）",
)
def delete_tag(
    tag_id: UUID,
    request: Request,
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_db),
) -> Response:
    ensure_can_write(principal)
    service.delete_tag(
        session, principal, tag_id, request_id=request_id(request)
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/tags/{tag_id}/review",
    response_model=TagOut,
    summary="复核接缝：approve 生效 / reject 保持草稿",
)
def review_tag(
    tag_id: UUID,
    payload: TagReview,
    request: Request,
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_db),
) -> TagOut:
    ensure_can_write(principal)
    return service.review_tag(
        session,
        principal,
        tag_id,
        payload,
        request_id=request_id(request),
    )


@router.get(
    "/tags/{tag_id}/history",
    response_model=list[HistoryOut],
    summary="标签变更历史（含子树 path 重算记录）",
)
def tag_history(
    tag_id: UUID,
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_db),
) -> list[HistoryOut]:
    return service.list_history(session, principal, tag_id)
