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


# —— trap 事件（第 30 张表，2026-11-06）——
#
# 这两个端点**挂在这里而不是 `create_app` 里的 `@app.get`**：按本模块开头的纪律，
# 新增端点走统一鉴权。它们需要的 engine / Redis / 时钟全在 `app.state` 上，
# 所以不需要 `create_app` 的闭包参数；序列化与查询复用 `httpapi` 里那两个 helper
# （函数内 import，避开「httpapi → httpapi_protected → httpapi」的循环）。


@protected.get("/api/v1/trap/events")
async def trap_event_list(request: Request, limit: int = 15, offset: int = 0,
                          source_ip: str | None = None,
                          switch_id: int | None = None,
                          port_ifindex: int | None = None,
                          event_type: str | None = None,
                          outcome: str | None = None,
                          include_suppressed: bool = False,
                          since: str | None = None,
                          until: str | None = None):
    """收到过的 trap，新的在前。**只读**：不连设备、不催采集、不改库。

    `include_suppressed` 缺省为假时**不返回被我们主动挡掉的结局**
    （上行口 / 去抖 / 近采 / 自激 / 队列满），但它们仍在库里、也在 `counts` 里——
    「收到了但被我挡了」与「设备没发」必须分得开。

    `undecoded` / `ifindex_mismatch` / `misconfigured_mibs` **不会被折叠**：
    那是故障证据，比事件本身更值得看。

    `total` 是**过滤后的全集条数**（先计数再切页）。界面拿它算页数，
    不要用 `len(items)` 代替——那只是这一页。
    """
    from netpulse import trap_events
    from netpulse.db import utcnow
    from netpulse.httpapi import parse_moment, switch_brief_map, trap_event_json

    since_at = parse_moment(since, utcnow()) if since else None
    until_at = parse_moment(until, utcnow()) if until else None
    state = request.app.state
    with Session(state.engine) as session:
        rows, total = trap_events.query(
            session, limit=limit, offset=offset,
            source_ip=source_ip, switch_id=switch_id,
            port_ifindex=port_ifindex, event_type=event_type,
            outcome=outcome, include_suppressed=include_suppressed,
            since=since_at, until=until_at,
        )
        switches = switch_brief_map(session, [row.switch_id for row in rows])
        counts = trap_events.count_by_outcome(session, since=since_at)
    return {"code": 0, "message": "ok", "data": {
        "items": [trap_event_json(row, switches) for row in rows],
        "total": total,
        "limit": max(1, min(int(limit), 500)),
        "offset": max(0, int(offset)),
        "counts": counts,
    }}


@protected.get("/api/v1/trap/stats")
async def trap_stats_view(request: Request, hours: int = 24):
    """接收端健康度 + 库内结局分布。

    **`published` 为 null 表示「listener 从未上报」，不是「收到 0 条」。**
    两者在排障上处置相反（去查进程 vs 去查设备），所以不许把 null 折成 0。

    `published.published_at` 是快照时刻。**用它算陈旧**：
    `packets_seen=0` 且 `published_at` 很新 = 进程活着但一包没来；
    `published_at` 停在半小时前 = 进程大概率已经不在。
    """
    from datetime import timedelta

    from netpulse import trap_events
    from netpulse import trap_stats as trap_stats_store
    # `DEVICE_SIDE_SUPPRESSION` 在 `trap_throttle`，**不在 `trap_stats`**。
    # 2026-11-06 真库联调时这里写成了 `trap_stats_store.DEVICE_SIDE_SUPPRESSION`，
    # 直接 500（AttributeError）——而 401 掩盖了它，单测也没打到这个端点。
    # 现在由 `TrapEndpointShapeTests` 钉住。
    from netpulse import trap_throttle
    from netpulse.db import utcnow
    from netpulse.httpapi import last_trap_ingest

    window = max(1, min(int(hours), 24 * 30))
    since_at = utcnow() - timedelta(hours=window)
    state = request.app.state
    with Session(state.engine) as session:
        counts = trap_events.count_by_outcome(session, since=since_at)
        ingest = last_trap_ingest(session)
    return {"code": 0, "message": "ok", "data": {
        "published": trap_stats_store.read_published(state.redis),
        "counts": counts,
        "window_hours": window,
        "last_ingest": ingest,
        "device_side_suppression": trap_throttle.DEVICE_SIDE_SUPPRESSION,
    }}
