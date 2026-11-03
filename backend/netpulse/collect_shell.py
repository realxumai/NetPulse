"""采集调度入口。开关默认关。开着但没有数据库会话时不取数。"""

import os

from sqlalchemy import update
from sqlalchemy.orm import Session

from netpulse.collect_health import round_lease_sec
from netpulse.host_lock import process_round_lock
from netpulse.models import Switch
from netpulse.settlement import touch_last_collect
from netpulse.snmp_source import MacSource
from netpulse.stores import configured_period


def snmp_enabled() -> bool:
    """周期采集开关。**默认关**（`SNMP_COLLECT_ENABLED=1` 才开）。

    默认关是为了不让 beat 空转。打开之后，`tick` 还要有数据库会话才会跑一轮。
    没有会话只返回 `needs_session`，不向设备发包。没有交换机记 `no_switches`，
    不写成采集失败。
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


def tick(
    source: MacSource | None = None,
    *,
    enabled: bool | None = None,
    session: Session | None = None,
    runtime=None,
    walk_fn=None,
    column_fn=None,
    cli_text_fn=None,
    now=None,
    keys=None,
    on_progress=None,
    workers=None,
    round_lock=None,
) -> dict:
    """一轮采集的入口。开关关着、或开着但没有会话时，都不取数。

    | reason | 含义 |
    |---|---|
    | `snmp_collect_disabled` | `SNMP_COLLECT_ENABLED` 关着（默认）。不是失败。 |
    | `needs_session` | 开关开了，但这次调用没有数据库会话。不 walk。 |
    | `round_busy` | **上一轮还在跑**（手工轮或 beat 轮）。不投下一轮。 |
    | `no_switches` | 没有华为在册设备。不是采集失败。 |
    | `dispatched` | 这一轮已经在同一次调用里收齐并结算。判定停在告警。 |

    **全局互斥（W2-2 / W2-4）**：beat 轮跑在 Celery worker 进程、手工轮跑在 Web
    进程，**两者之间没有共享的进程内状态**（`runtime.gate` 每次都是新建的）。
    而两轮同时跑的后果不是「多采一遍」——**同一轮数据被算两次**，
    `miss_rounds` 推进两次 → **在线终端被误判离线**（§4.5）。
    所以这里拿**跨进程的全局轮次锁**（`host_lock.RoundLock`）；拿不到就是
    `round_busy`。

    barrier 留在同一次调用里。当前 Celery 没有 result backend，按交换机拆任务
    会在半轮上结算。`walk_fn` 只在测试里注入；不传就用锁定版 PySNMP。
    """
    if enabled is None:
        enabled = snmp_enabled()
    if not enabled:
        return {"dispatched": False, "reason": "snmp_collect_disabled"}
    if session is None:
        return {"dispatched": False, "reason": "needs_session"}
    from netpulse.collect_worker import run_collect_round

    lock = round_lock if round_lock is not None else process_round_lock()
    # **租约现算，不写死 `max(180, 2×P)`**（2026-11-02，V7 §5.6 ①）：
    # `P=150` 时旧写法给 300 秒，而实测轮长上界 517.9 秒——租约短于一轮，
    # 且轮次锁原先**没有续租**，key 一到就消失，下一轮照拿，于是两轮真并行
    # （40 轮实测 19 次重叠、最大 190.6 秒）。`round_lease_sec` 读不到就退回
    # `max(180, 2×P)`，**不会因为算不出上界而挡住这一轮**。
    ttl = round_lease_sec(configured_period(), session=session)
    if not lock.try_acquire(ttl):
        # **上一轮还在跑**：不排队、不叠加，也不写轮次记录（那不是一轮）。
        return {"dispatched": False, "reason": "round_busy"}
    try:
        return run_collect_round(
            session,
            now=now,
            keys=keys,
            walk_fn=walk_fn,
            column_fn=column_fn,
            cli_text_fn=cli_text_fn,
            runtime=runtime,
            source=source,
            on_progress=on_progress,
            workers=workers,
            # **把锁本身交给这一轮**：轮里的续租失败要能挡住 `enforce` 投递
            # （§2.4 第 4 条在轮次层面的落点）。2026-10-30 修过同款「漏传锁」，
            # 所以这条接线由 `RoundLockWiringTests` 分别钉住 beat 与手工两个入口。
            round_lock=lock,
        )
    finally:
        lock.release()


def apply_collect_clock(session: Session, outcomes: dict[int, str], now) -> set[int]:
    """只给成功终态写 last_collect_time。失败、丢弃、超时、熔断都不写。"""
    ready = touch_last_collect(outcomes)
    if not ready:
        return ready
    session.execute(update(Switch).where(Switch.id.in_(ready)).values(last_collect_time=now))
    return ready
