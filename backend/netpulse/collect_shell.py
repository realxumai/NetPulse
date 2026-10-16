"""采集调度空壳。SNMP 关闭时不给交换机打失败，也不刷新 last_collect_time。"""

import os

from sqlalchemy import update
from sqlalchemy.orm import Session

from netpulse.models import Switch
from netpulse.settlement import touch_last_collect
from netpulse.snmp_source import MacSource


def snmp_enabled() -> bool:
    """周期采集开关。**默认关**（`SNMP_COLLECT_ENABLED=1` 才开）。

    一期不启用周期采集，但**理由不是「代码还没写」**：`MacSource.walk` 已实现
    （见 `snmp_source`），真正没写的是**把逐台结果汇进 barrier 的 worker**。
    默认关是为了不空转、不误采集；**打开开关不会立刻采集**，会返回
    `worker_not_wired`。没有交换机也要如实说成没有，**不能写成采集失败**
    （AGENTS.md）。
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
    """采集调度的入口。**只报状态，不自己 walk**（2026-10-16 改）。

    ## 为什么不再在这里调 `walk`

    原实现在这里调 `walker.walk(0)`（`0` 是占位），靠捕 `CollectionNotReady`
    来表达「一期不采集」。那是把**两件事混成一件**：

    - `MacSource.walk` 的实现是否可用（**已可用**，见 `snmp_source`）；
    - 周期采集这个**开关**是否打开（`SNMP_COLLECT_ENABLED`，默认关）。

    混在一起的代价：`walk` 一旦实现，这里就必须跟着改，
    而「一期不采集」这个事实会从代码里消失——后来人读 `tick` 只会看到
    「打开开关就采集」，而那不是事实。

    **现在分三态**，每一态都对应一件具体的事：

    | reason | 含义 |
    |---|---|
    | `snmp_collect_disabled` | `SNMP_COLLECT_ENABLED` 关着（**默认**）。**这一态不是失败**：没有交换机也不该写成采集失败（AGENTS.md）。 |
    | `worker_not_wired` | 开关开了，但采集 worker 还没接上。`worker` 是下一步；它要把逐台结果汇进 `barrier.CollectRound`，**不是在这个函数里现调 walk 能替代的**。 |
    | （将来）`dispatched` | worker 已接上并投递。**投递之后要等 barrier 收齐才能结算**，且「上一轮 barrier 未结束时不投下一轮」。 |

    `source` 参数保留是为了将来 worker 接线时在这里注入——**现在不用它**，
    但删掉会让接线那天先改签名再改逻辑，两步。
    """
    del source                                   # 接线前不用，但签名先留着
    if enabled is None:
        enabled = snmp_enabled()
    if not enabled:
        return {"dispatched": False, "reason": "snmp_collect_disabled"}
    return {"dispatched": False, "reason": "worker_not_wired"}


def apply_collect_clock(session: Session, outcomes: dict[int, str], now) -> set[int]:
    """只给成功终态写 last_collect_time。失败、丢弃、超时、熔断都不写。"""
    ready = touch_last_collect(outcomes)
    if not ready:
        return ready
    session.execute(update(Switch).where(Switch.id.in_(ready)).values(last_collect_time=now))
    return ready
