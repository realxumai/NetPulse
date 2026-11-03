"""催采：前端两个「跑一轮」按钮的唯一落点（2026-11-03，单入口改造）。

采集轮只有一条发起路径——beat 看门狗投 `collect_tick`，由
`collect_schedule` 的 `due` 键决定节奏。这里的两个按钮**不再并行跑轮**，
只置 `netpulse:collect:urge`：当前轮结算后立即投下一轮（gap=0 一次）。
这样 2026-10-30 那类「两个入口漏传锁」的事故从结构上消失。

**为什么单独一个模块**：httpapi 里的闭包测不到（没有 HTTP 层时无法构造），
而这里的判据（开关关着要 409、Redis 不可用要 503、审计要落）值得被单测钉住。
"""

from __future__ import annotations

from netpulse.collect_health import round_lease_sec
from netpulse.collect_schedule import request_urge
from netpulse.collect_shell import snmp_enabled
from netpulse.errors import ApiError


def urge(session, *, redis, period_sec: int, engine, user, now, ip_source) -> dict:
    """置催采标志并写审计。**不跑轮、不排队、不叠加**。

    | 情况 | 结果 |
    |---|---|
    | 采集开关关着 | `409 collect_disabled`——没有循环消费这个标志 |
    | Redis 不可用 | `503 redis_unavailable`——标志写了也没人看 |
    | 已有待跑的标志 | 合并（`coalesced=True`），不延长 TTL、不叠加轮次 |
    """
    if not snmp_enabled():
        # 没有循环在跑，标志没人消费——**显式报不可用**，别让操作者
        # 以为「点过了就会采」。
        raise ApiError(409, "collect_disabled")
    if redis is None:
        raise ApiError(503, "redis_unavailable")
    ttl = round_lease_sec(period_sec, engine=engine)
    data = request_urge(redis, ttl_sec=ttl)
    from netpulse.services import _audit

    _audit(
        session, user.username, "collect.urge", "collect_round", "-",
        {"requested": True, "coalesced": data["coalesced"],
         "urge_ttl_sec": ttl, "sends": False},
        now, ip_source,
    )
    return data
