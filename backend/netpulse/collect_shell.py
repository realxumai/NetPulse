"""采集调度入口。开关默认关。开着但没有数据库会话时不取数。"""

import logging
import os

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from netpulse.models import Switch
from netpulse.settlement import touch_last_collect
from netpulse.snmp_source import MacSource
from netpulse.stores import configured_period

log = logging.getLogger(__name__)

#: 2026-11-05 B3-1（H-01）：按在册设备对账补种的节流键与周期。
#: 每跳（10 秒）查一次全表没必要；60 秒一次足够把「停采恢复 / 新登记」
#: 重新拉回排程，也不至于给达梦添一个 6 次/分钟的常驻查询。
RECONCILE_DUE_KEY = "netpulse:collect:reconcile:due"
RECONCILE_DUE_INTERVAL_SEC = 60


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


def apply_collect_clock(session: Session, outcomes: dict[int, str], now) -> set[int]:
    """只给成功终态写 last_collect_time。失败、丢弃、超时、熔断都不写。"""
    ready = touch_last_collect(outcomes)
    if not ready:
        return ready
    session.execute(update(Switch).where(Switch.id.in_(ready)).values(last_collect_time=now))
    return ready


# ---- 逐设备派发（2026-11-03，V7 §2.5.2）-------------------------------------
#
# 派发器每 10 秒一跳：回收过期 inflight → 取到期设备 → 逐台 claim → 投
# `poll_switch`。**这里不取数、不结算**，所以不开事务、不碰 device_ledger。


def seed_if_empty(session: Session, schedule, *, period_sec: int) -> int:
    """首次部署 / Redis 恢复 / 全部停采后恢复：给在册设备补 due（带抖动）。"""
    from netpulse.collect_store import collect_targets

    if schedule.due_total() > 0:
        return 0
    targets = collect_targets(session)
    return schedule.seed([switch.id for switch in targets], period_sec=period_sec)


def reconcile_due(session: Session, schedule, *, period_sec: int) -> int:
    """按在册设备对账：只给「在册但不在 due」的设备补种（2026-11-05 B3-1）。

    **为什么 `seed_if_empty()` 不够**：它只在 `due_total == 0` 时跑。停采设备
    到期被 `dispatch_due` 的 `not_eligible` 分支 `remove()` 之后，只要其它 76 台
    还在 due 里，这台就永远回不来——覆盖率分母有它、排程集合没它，界面上
    还看不出停采。新登记 / 重新激活 / vendor 修正走的是同一条路径。

    `ZADD NX` 幂等、不毁已有锚点；`jitter=False` 让恢复的设备立即到期
    （改 `jitter=True` 会让恢复动作最多晚一个 P，需在 CHANGELOG 说明）。
    """
    from netpulse.collect_store import collect_targets

    targets = {str(int(switch.id)) for switch in collect_targets(session)}
    present = schedule.due_members()
    missing = sorted(targets - present, key=int)
    if not missing:
        return 0
    return schedule.seed([int(sid) for sid in missing],
                         period_sec=period_sec, jitter=False)


def dispatch_probes(*, session: Session, schedule, limit: int, period_sec: int,
                    enqueue_probe, now: float | None = None) -> dict:
    """先处理 trap 探测请求，再让周期轮用剩下的槽。

    **探测与周期轮共用 `inflight`**：先 claim 探测，随后 `dispatch_due` 按
    `room = W − inflight` 认领时自然把它们算进去，不会超并发。
    `claim_probe` 失败（该台周期轮正在跑）**请求留在队列**，下一跳再试；
    不可采 / 已停采的台直接丢弃，不让一条请求永远占着位置。
    """
    from netpulse import trap_probe
    from netpulse.collect_health import device_lease_sec
    from netpulse.models import Switch

    out = {"probe_pending": 0, "probe_claimed": [], "probe_expired": 0,
           "probe_removed": []}
    if enqueue_probe is None or not trap_probe.enabled() \
            or not hasattr(schedule, "claim_probe"):
        return out
    import time as _time
    # 与 Scheduler 用同一个时钟：探测请求的 score/过期判定必须和派发器一致，
    # 否则测试里注入的假时钟会把「刚写入」判成「已过期」。
    clock = getattr(schedule, "_clock", None)
    moment = (float(clock()) if callable(clock) else _time.time()) \
        if now is None else float(now)
    client = getattr(schedule, "client", None)
    out["probe_expired"] = trap_probe.drop_expired(client, now=moment)
    rows = trap_probe.pending(client, now=moment)
    out["probe_pending"] = len(rows)
    if not rows:
        return out
    inflight = schedule.inflight_ids()
    room = max(0, int(limit) - len(inflight))
    if room <= 0:
        return out
    candidates = [sid for sid, _ in rows if sid not in inflight][:room]
    switches = {sw.id: sw for sw in session.scalars(
        select(Switch).where(Switch.id.in_(candidates)))} if candidates else {}
    for switch_id in candidates:
        switch = switches.get(switch_id)
        if (switch is None or not switch.is_active or switch.vendor != "huawei"
                or getattr(switch, "collect_paused", False)):
            trap_probe.discard(client, switch_id)
            out["probe_removed"].append(switch_id)
            continue
        lease = device_lease_sec(switch_id, session=session, period_sec=period_sec)
        claim = schedule.claim_probe(switch_id, lease_sec=lease)
        if claim is None:
            continue
        trap_probe.discard(client, switch_id)
        try:
            enqueue_probe(claim)
        except Exception:                               # noqa: BLE001
            # 入队失败：释放 inflight，请求已经丢弃 → 让周期轮兜底。
            schedule.abort(claim)
            log.exception("trap 探测入队失败 switch=%s", switch_id)
            continue
        out["probe_claimed"].append(switch_id)
    return out


def dispatch_due(*, session: Session, schedule, limit: int, period_sec: int,
                 enqueue, enqueue_probe=None) -> dict:
    """取到期设备并投递。`enqueue(claim)` 由调用方注入（生产是 Celery，测试是列表）。

    返回 `claimed / removed / reaped / due` 四个数，供派发记录与验收读。
    """
    from netpulse.collect_health import device_lease_sec
    from netpulse.models import Switch

    schedule.heartbeat()
    reaped = schedule.reap()
    probes = dispatch_probes(
        session=session, schedule=schedule, limit=limit,
        period_sec=period_sec, enqueue_probe=enqueue_probe)
    # **在途任务先占额度**：否则每 10 秒都会按 W 再抢一批，队列里堆出 2~3 倍
    # 的待跑任务，`inflight` 也不再等于"实际在跑几台"。
    #
    # **但只在 due 上截断是不够的**（2026-11-03 上线实测）：`claim` 刻意不改
    # due（崩溃后"下一次该什么时候跑"的真值要留着），所以在跑的那几台**仍然
    # 排在最前面**。只取 `room` 条的话，每次取到的都是同一批在跑的台，其余
    # 到期设备永远轮不到——实测 19 并发只跑出 11~12 台、中位间隔从 150 秒
    # 掉到 271 秒。所以：**多取"在途台数"条，过滤掉在途的，再取 room**。
    inflight = schedule.inflight_ids()
    room = max(0, int(limit) - len(inflight))
    candidates = schedule.due_ids(limit=room + len(inflight))
    ids = [switch_id for switch_id in candidates if switch_id not in inflight][:room]
    claimed: list[int] = []
    removed: list[int] = []
    # 一次批查全部候选设备（§30.28 D4）：原来每个 id 一次 `session.get`，
    # 到期设备多时是 N+1。
    switches = {sw.id: sw for sw in session.scalars(
        select(Switch).where(Switch.id.in_(ids)))} if ids else {}
    for switch_id in ids:
        switch = switches.get(switch_id)
        if (switch is None or not switch.is_active or switch.vendor != "huawei"
                or getattr(switch, "collect_paused", False)):
            schedule.remove(switch_id)
            removed.append(switch_id)
            continue
        lease = device_lease_sec(switch_id, session=session, period_sec=period_sec)
        claim = schedule.claim(switch_id, lease_sec=lease)
        if claim is None:
            continue
        try:
            enqueue(claim)
        except Exception:                               # noqa: BLE001
            # 入队失败：还回去，下一跳重试。**不能吞**——吞了这台就永远不采。
            schedule.abort(claim)
            raise
        claimed.append(switch_id)
    return {"claimed": claimed, "removed": removed, "reaped": reaped,
            "due": len(ids), **probes}
