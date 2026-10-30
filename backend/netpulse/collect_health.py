"""采集健康度。只看上次成功时间是否超过 2 × P。从未采集过的不算过期。"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from netpulse.models import DetectionEvent, Switch

DEFAULT_PERIOD_SEC = 60


def is_collect_stale(last_collect_time, now: datetime, period_sec: int = DEFAULT_PERIOD_SEC) -> bool:
    if last_collect_time is None or period_sec <= 0:
        return False
    moment = now
    if last_collect_time.tzinfo is None and moment.tzinfo is not None:
        moment = moment.replace(tzinfo=None)
    elif last_collect_time.tzinfo is not None and moment.tzinfo is None:
        moment = moment.replace(tzinfo=last_collect_time.tzinfo)
    return moment - last_collect_time > timedelta(seconds=2 * period_sec)


def freshness(session, now: datetime, period_sec: int = DEFAULT_PERIOD_SEC,
              params_source: str | None = None) -> dict:
    """页面横幅用的采集新鲜度。**只读**：不连设备、不改库。

    为什么会有一条「静默失效」缺口：`stale_collect_events` 只在**跑采集的时候**
    判过期，所以采集一旦停摆，它自己永远不会被触发——库里最后一条 `collect_stale`
    就停在停摆前那一轮（2026-10-27 实测：采集停了 18 小时，页面上没有任何迹象）。
    横幅换了个方向问同一个问题：**距离上一次成功采集过了多久**，与有没有人在跑无关。

    `last_collect_at` 取所有在册设备的 `max(last_collect_time)`：那是设备真的被
    采到的标记。全部为空时 `never_collected=True`，此时不算过期（首次部署不该报警）。

    `params_source` 透传 `P` 的来源（`stored` / `default_fallback`）。**阈值是
    `2 × P` 算出来的**，`P` 若是回落值，横幅上的「阈值 180 秒」就是一个没人确认过的
    数——不标出来，运维没法判断该改 `P` 还是该查采集。

    `is_active` 用 `== True` 而不是 `is_(True)`：达梦的 `DMBoolean` 只重写了
    `bind_processor`，`is_(True)` 会生成 `= true` 而报 `[CODE:-2007]`（AGENTS.md）。
    """
    rows = session.execute(
        select(Switch.name, Switch.last_collect_time).where(Switch.is_active == True)  # noqa: E712
    ).all()
    stamps = [last for _, last in rows if last is not None]
    last = max(stamps) if stamps else None

    stale_names = [
        name for name, stamp in rows
        if stamp is not None and is_collect_stale(stamp, now, period_sec)
    ]
    age_sec = None
    if last is not None:
        moment = now
        if last.tzinfo is None and moment.tzinfo is not None:
            moment = moment.replace(tzinfo=None)
        elif last.tzinfo is not None and moment.tzinfo is None:
            moment = moment.replace(tzinfo=last.tzinfo)
        age_sec = max(0, int((moment - last).total_seconds()))

    stale = bool(age_sec is not None and age_sec > 2 * max(1, period_sec))
    return {
        "period_sec": period_sec,
        "params_source": params_source,
        "threshold_sec": 2 * max(1, period_sec),
        "last_collect_at": last.strftime("%Y-%m-%dT%H:%M:%SZ") if last else None,
        "age_sec": age_sec,
        "stale": stale,
        "never_collected": last is None,
        "active_count": len(rows),
        "stale_count": len(stale_names),
        "stale_switches": stale_names[:8],
    }


def stale_collect_events(session, switch_ids: list[int], now: datetime,
                         period_sec: int = DEFAULT_PERIOD_SEC) -> list[dict]:
    """在刷新 `last_collect_time` 之前调用。本轮成功的那台也会在刷新前被看到。

    **每台每小时最多一条**（V7 §26.4）：去重键 `(switch_id, hour)`。旧的写法
    「每轮每台一条」在 20 台规模上一夜能造上万行，`detection_events` 灌满之后
    真正的检测事件就被埋掉了。去重查的是**本小时内已写下的行**，不另存状态——
    多一列/一张表就多一处会和事实走散的地方。
    """
    if session is None or not switch_ids:
        return []
    rows = session.execute(
        select(Switch.id, Switch.last_collect_time).where(Switch.id.in_(switch_ids))
    ).all()
    hour_start = now.replace(minute=0, second=0, microsecond=0)
    already = set(session.scalars(
        select(DetectionEvent.switch_id).where(
            DetectionEvent.event_type == "collect_stale",
            DetectionEvent.switch_id.in_(switch_ids),
            DetectionEvent.created_at >= hour_start,
        )).all())
    events = []
    for switch_id, last in rows:
        if switch_id in already:
            continue
        if not is_collect_stale(last, now, period_sec):
            continue
        events.append({
            "event_type": "collect_stale",
            "switch_id": switch_id,
            "severity": "warning",
            "detail": f"last_collect_time 超过 2×P（P={period_sec}s）",
        })
    return events
