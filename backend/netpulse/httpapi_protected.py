"""新增端点的统一鉴权 router（2026-11-05 B2-5，H-11）。

**为什么不改现有 70 条路由**：它们逐条手写 `user_from_session(...)`，全部有校验，
一次性迁移面大、风险中，列 P3。本期只立一条纪律：**此后新增的端点必须挂在
`protected` 上**，由 `test_asgi_smoke.py` 的路径基线 ratchet 钉住——新增一个
没挂鉴权的 `/api/v1/` 路由，测试立刻红。

`require_session` 从 `request.app.state` 取 engine / 主密钥 / 时钟，不复制
`create_app` 的闭包参数，避免再出现「两处真相不同步」的静默失效。
"""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from netpulse.auth import bearer, user_from_session


def require_session(request: Request) -> str:
    """校验 Bearer 会话并返回用户名；未登录 / 已撤销 / 过期一律 401。"""
    state = request.app.state
    with Session(state.engine) as session:
        return user_from_session(
            session, bearer(request.headers), state.master_raw, state.clock()
        ).username


#: 新端点一律 `@protected.get/post/...`，不要再手写 `user_from_session`。
protected = APIRouter(dependencies=[Depends(require_session)])
