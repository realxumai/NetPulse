"""采集调度空壳。SNMP 关闭时不给交换机打失败，也不刷新 last_collect_time。"""

import os

from sqlalchemy import update
from sqlalchemy.orm import Session

from netpulse.models import Switch
from netpulse.settlement import touch_last_collect
from netpulse.snmp_source import CollectionNotReady, MacSource


def snmp_enabled() -> bool:
    return os.environ.get("SNMP_COLLECT_ENABLED") == "1"


def tick(source: MacSource | None = None, *, enabled: bool | None = None) -> dict:
    """不投递下一轮，也不连接 dot1qTpFdbPort。"""
    if enabled is None:
        enabled = snmp_enabled()
    if not enabled:
        return {"dispatched": False, "reason": "snmp_collect_disabled"}
    walker = source or MacSource()
    try:
        walker.walk(0)
    except CollectionNotReady:
        return {"dispatched": False, "reason": "collection_not_ready"}
    return {"dispatched": False, "reason": "walk_unexpected"}


def apply_collect_clock(session: Session, outcomes: dict[int, str], now) -> set[int]:
    """只给成功终态写 last_collect_time。失败、丢弃、超时、熔断都不写。"""
    ready = touch_last_collect(outcomes)
    if not ready:
        return ready
    session.execute(update(Switch).where(Switch.id.in_(ready)).values(last_collect_time=now))
    return ready
