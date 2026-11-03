"""采集调度入口。开关默认关。开着但没有数据库会话时不取数。"""

import logging
import os

from sqlalchemy import update
from sqlalchemy.orm import Session

from netpulse.collect_health import round_lease_sec
from netpulse.host_lock import process_round_lock
from netpulse.models import Switch
from netpulse.settlement import touch_last_collect
from netpulse.snmp_source import MacSource
from netpulse.stores import configured_period

log = logging.getLogger(__name__)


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
    schedule=None,
) -> dict:
    """一轮采集的入口。开关关着、或开着但没有会话时，都不取数。

    | reason | 含义 |
    |---|---|
    | `snmp_collect_disabled` | `SNMP_COLLECT_ENABLED` 关着（默认）。不是失败。 |
    | `needs_session` | 开关开了，但这次调用没有数据库会话。不 walk。 |
    | `not_due` | **锚定排程还没到点**（`due` 在未来且没有催采）。不跑，也不写库。 |
    | `in_flight` | 本次 tick 之外的另一个 tick 已抢到但还没开始跑（`inflight` 在）。 |
    | `round_busy` | **上一轮还在跑**（轮次锁被占）。不投下一轮。 |
    | `no_switches` | 没有华为在册设备。不是采集失败。 |
    | `dispatched` | 这一轮已经在同一次调用里收齐并结算。判定停在告警。 |

    **单入口（2026-11-03）**：采集轮只由 beat 看门狗投递的 `collect_tick`
    发起；前端那两个「手动跑一轮」已降级成**催采标志**（`collect_urge`），
    不再并行跑轮。两轮同时跑的后果不是「多采一遍」——**同一轮数据被算两次**，
    `miss_rounds` 推进两次 → **在线终端被误判离线**（§4.5）。轮次锁仍然保留，
    作为**纯保险**（残锁、手工调 tick、未来多入口）。

    **锚定排程**：`schedule` 传 [`CollectScheduler`](collect_schedule.py) 时，
    这一跳先过 `claim` 闸门（due/urge/inflight 三键），结算后由 `finish`
    把下一轮排到 `起始 + max(P, 轮长)`。**`schedule=None` 保留旧的直调语义**
    （离线夹具 / 单测），生产路径必须传——漏传会让看门狗每 10 秒开一轮。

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
    period = configured_period()
    ttl = round_lease_sec(period, session=session)
    claim = None
    if schedule is not None:
        # **claim 放在这里而不是任务里**：任务侧先建连接的话，
        # 「抢到了、但连接建失败」就没有 `finish` 的路径——urge 白消费、
        # due 不推进。抢跑是权威判定，必须和结算成对出现。
        claim = schedule.claim(period_sec=period, lease_sec=ttl)
        if claim.code == 0:
            return {"dispatched": False, "reason": "in_flight"}
        if claim.code == -1:
            return {"dispatched": False, "reason": "round_busy"}
        if claim.code == -2:
            return {"dispatched": False, "reason": "not_due"}
    if not lock.try_acquire(ttl):
        # **上一轮还在跑**：不排队、不叠加，也不写轮次记录（那不是一轮）。
        # 抢到的那个 inflight 要还回去，被消费的 urge 也要恢复——
        # 否则这一跳的催采被吞，due 停在过去，下一跳会把「锁忙」当成「没催过」。
        if claim is not None:
            schedule.abort(claim, lease_sec=ttl)
        return {"dispatched": False, "reason": "round_busy"}
    scheduling = None
    result = None
    try:
        result = run_collect_round(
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
            # 所以这条接线由 `RoundLockWiringTests` 钉住。
            round_lock=lock,
        )
    finally:
        if claim is not None:
            try:
                scheduling = schedule.finish(claim, period_sec=period)
            except Exception:                      # noqa: BLE001
                # **结算路径不遮原始异常**：失败轮也要排下一轮，
                # 否则一轮异常就把整个循环停掉，只能等人工重启 worker。
                log.exception("collect scheduling finish failed")
        lock.release()
    if result is not None and scheduling is not None:
        result["scheduling"] = scheduling
    return result


def apply_collect_clock(session: Session, outcomes: dict[int, str], now) -> set[int]:
    """只给成功终态写 last_collect_time。失败、丢弃、超时、熔断都不写。"""
    ready = touch_last_collect(outcomes)
    if not ready:
        return ready
    session.execute(update(Switch).where(Switch.id.in_(ready)).values(last_collect_time=now))
    return ready
