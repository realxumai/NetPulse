"""采集调度空壳。SNMP 关闭时不给交换机打失败，也不刷新 last_collect_time。"""

import os

from sqlalchemy import update
from sqlalchemy.orm import Session

from netpulse.models import Switch
from netpulse.settlement import touch_last_collect
from netpulse.snmp_source import CollectionNotReady, MacSource


def snmp_enabled() -> bool:
    """周期采集开关。默认关，且**打开也不能让 MacSource.walk 真的去 walk**。

    一期不连接设备：没有交换机也要如实说成没有，不能写成采集失败。见 AGENTS.md。
    """
    return os.environ.get("SNMP_COLLECT_ENABLED") == "1"


def probe_enabled() -> bool:
    """主动探测开关，**默认开**。与周期采集分开，见 V7 §4.3.1。

    为什么不能和 snmp_enabled() 共用一个开关：那个开关管的是「按周期自动采集」，
    它一开 celery beat 就会注册 60 秒一次的 collect_tick，一期是空转。而「重新探测」
    是人在界面上点一下、跑一次只读查询就结束，既不结算也不占周期。两件事的触发方式、
    风险面、失败后果都不一样，绑在一起就会互相拖累。

    设 SNMP_PROBE_ENABLED=0 可以把主动探测也关掉——排查误报、或把设备移出管理范围时用。
    """
    return os.environ.get("SNMP_PROBE_ENABLED", "1") != "0"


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
