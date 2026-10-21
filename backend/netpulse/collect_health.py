"""采集健康度。只看上次成功时间是否超过 2 × P。从未采集过的不算过期。"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from netpulse.models import Switch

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


def stale_collect_events(session, switch_ids: list[int], now: datetime,
                         period_sec: int = DEFAULT_PERIOD_SEC) -> list[dict]:
    """在刷新 `last_collect_time` 之前调用。本轮成功的那台也会在刷新前被看到。"""
    if session is None or not switch_ids:
        return []
    rows = session.execute(
        select(Switch.id, Switch.last_collect_time).where(Switch.id.in_(switch_ids))
    ).all()
    events = []
    for switch_id, last in rows:
        if not is_collect_stale(last, now, period_sec):
            continue
        events.append({
            "event_type": "collect_stale",
            "switch_id": switch_id,
            "severity": "warning",
            "detail": f"last_collect_time 超过 2×P（P={period_sec}s）",
        })
    return events
