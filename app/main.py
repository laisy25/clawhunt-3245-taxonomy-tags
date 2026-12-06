"""应用工厂。"""

from __future__ import annotations

import uuid

from fastapi import FastAPI, Request

from .errors import install_error_handlers
from .routers import tags

DESCRIPTION = """
会员空间平台 · 字典与标签中心：标签增删改接口（S2-TAX-002）。

* `POST /api/taxonomy/dicts/{dict_code}/tags`：新建标签，默认 `status=draft`、`activated_at=NULL`，待复核生效。
* `PATCH /api/taxonomy/tags/{tag_id}`：修改名称、定义、别名、排序、上级；改上级时本节点与整棵子树的 `path`、`level` 在同一事务内重算，并逐条写入 `taxonomy_tag_history`。
* `DELETE /api/taxonomy/tags/{tag_id}`：只允许删除**从未生效过**的草稿；`activated_at` 非空返回 409。
* `POST /api/taxonomy/tags/{tag_id}/review`：最小复核接缝（approve 生效 / reject 保持草稿）。
* 写权限只有知识管理员（`knowledge_admin`）与运营主管（`ops_supervisor`），其余角色 403。
* 身份来自 S2-IAM 接口桩：`X-Actor-Id` / `X-Actor-Roles` / `X-Org-Id` / `X-Site-Id` / `X-Request-Id`。
""".strip()


def create_app() -> FastAPI:
    app = FastAPI(
        title="会员空间平台 · 字典与标签中心",
        version="1.0.0",
        description=DESCRIPTION,
        docs_url="/docs",
        openapi_url="/openapi.json",
    )
    install_error_handlers(app)
    app.include_router(tags.router)

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        rid = (request.headers.get("X-Request-Id") or "").strip() or str(uuid.uuid4())
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response

    @app.get("/healthz", tags=["ops"], summary="存活探针")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
