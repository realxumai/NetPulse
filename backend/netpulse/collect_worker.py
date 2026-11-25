"""把一轮采集收口。默认不从 `tick` 进来：周期采集开关关着时根本不会调用这里。

barrier 在同一次调用里收齐。拆成每台一个 Celery 任务要有结果后端才能等齐再结算；
当前只有 broker，没有 result backend。半轮先结算会把没回来的设备写成失败。
所以本波不按 IP 分队列，也不在 tick 里把每台 `delay` 出去。

熔断计数和 per-host 锁在这次进程里。库表没有失败计数字段，不为此改表。
多进程各自计数，重启即清零。这是本波的边界，不是全网熔断的最终形态。
"""

from __future__ import annotations

import json
import logging
import os
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from netpulse.barrier import RoundGate
from netpulse import icmp_probe, status_probe
from netpulse.collect_columns import (
    ColumnIncomplete,
    SIDE_TIERS,
    columns_for_tiers,
    parse_arp,
    parse_bridge_ifindex,
    parse_entity_serial,
    parse_if_table,
    parse_lldp,
    parse_pvid,
    port_comment,
    port_kind,
    side_column_walker,
    svi_vlan_id,
    tiers_due,
)
from netpulse.collect_round import FetchNotReady, run_round, start_round
from netpulse.collect_store import (
    bind_sightings,
    collect_targets,
    load_inputs,
    persist_decision_events,
    persist_round,
)
from netpulse.enforce_plan import (
    KIND_DRIFT,
    KIND_ENQUEUE,
    EnforcePlan,
    plan_round,
)
from netpulse.errors import StoreDown
from netpulse.host_lock import (
    LOCK_TTL_SEC,
    RENEW_INTERVAL_SEC,
    Renewer,
    lock_mode,
    next_round_seq,
    redis_client,
)
from netpulse.models import (
    BlockRecord,
    DetectionEvent,
    DeviceLedger,
    LldpNeighbor,
    Switch,
    SwitchPort,
    SwitchSvi,
)
from netpulse.settlement import PortState, terminal_places
from netpulse.snmp_source import (
    CollectionFailed,
    CollectionNotReady,
    MacSource,
)

COLLECT_TIMEOUT_SEC = 60


def _next_fail_count(fail_count: int, kind: str) -> int:
    """连续失败计数。**只是只读指标**（日志 / 看板排序），不参与任何调度决策。

    原来的熔断判定（`CIRCUIT_FAILS` / `circuit_open` / `backoff_seconds`）已按
    V7 §10.1 删除——**自动熔断会让关机 16 小时的班次设备在恢复后第一轮采不到**。
    这里保留计数，是因为「这台连续失败了几轮」仍然是排障时最容易看的一项。
    两种不可达也算失败：设备确实没答上来。
    """
    if kind == "drop":
        return fail_count
    if kind == "success":
        return 0
    return fail_count + 1


def _write_status(session, *, samples, terminals, skipped, unconfigured, now,
                  period_sec: int, round_no: int, enabled: bool = True,
                  load_by_switch: dict | None = None) -> dict:
    """写状态看板的两张表（V7 §26.2）。**用独立会话**，失败不影响本轮结算。

    为什么要另开一个：`record_round` 出错时会 `rollback()`，而采集轮那个会话里
    还挂着没提交的 MAC 结算——同一个会话回滚会把整轮结果一起丢掉。
    **看板是辅助面，MAC 结算才是主线**，所以这里宁可写不进去也要让轮次跑完。
    写不进去的原因会原样放进轮次结果（`status.error`），运维看得见——
    例如「016 还没跑」，那是部署顺序问题，不该表现为「看板是空的」。
    """
    from sqlalchemy.orm import Session as OrmSession

    from netpulse import status_store

    report = {"written": 0, "unconfigured": len(unconfigured), "error": None,
              "bucket_sec": status_store.BUCKET_SEC}
    if not enabled:
        return report
    try:
        with OrmSession(bind=session.get_bind()) as status_session:
            for switch, why in unconfigured:
                status_store.record_unconfigured(
                    status_session, switch.id, why, now=now, round_no=round_no)
            part = status_store.record_round(
                status_session, samples, terminals, now=now, period_sec=period_sec,
                round_no=round_no, skipped=skipped, load_by_switch=load_by_switch)
            status_session.commit()
        report.update(part)
    except SQLAlchemyError as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"[:300]
    return report

# ---------------------------------------------------------------------------
# 轮次号（2026-10-22，W2-1 旁路列降频）
#
# 降频要按「轮」错开：`round_no % N == switch_id % N`（见 `collect_columns.tiers_due`）。
# 所以需要一个**全局单调递增的轮次号**。
#
# **基线从 `task_runs` 取**：每轮收尾写一行（`task_name='collect_snmp'`），
# 所以进程重启后接着数，不会从头开始——否则重启一次就把所有档位重排一遍，
# 出现「所有设备同时到点」的一轮。
#
# **进程内计数，不是跨进程的**。多副本部署时两个进程的 `round_no` 各自递增，
# 同一台设备可能被两个进程各采一次（多采无害），也可能两边的取模错开不同
# （仍然覆盖得到，**不会漏**）。**但要精确保证「每 N 轮恰好一次」就必须改成
# 跨进程的**——这件事要和 W2-2 的 Redis per-host 锁一起做，本轮明确不做。
_ROUND_LOCK = threading.Lock()
_ROUND_SEQ: int | None = None


def next_round_no(session) -> int:
    """取本轮的轮次号（从 1 开始）。

    **优先用 Redis 的全局序列**（W2-2）：多副本下每个进程拿到的是**同一个序列**，
    于是「这一轮谁采哪一档」在全局一致——**降频的错开不会被两套序列打乱**
    （V7 §4.3.9 的边界一）。Redis 不可用时回落到进程内计数 + `task_runs` 基线，
    那一刻多副本的精确性不成立（已记在 V7）。

    **每轮只加一次**——`run_collect_round` 一轮只调一次。
    """
    global _ROUND_SEQ
    with _ROUND_LOCK:
        if _ROUND_SEQ is None:
            from sqlalchemy import func

            from netpulse.models import TaskRun
            from netpulse.task_runs import ROUND_TASK

            try:
                base = int(session.scalar(
                    select(func.count()).select_from(TaskRun)
                    .where(TaskRun.task_name == ROUND_TASK)
                ) or 0)
            except Exception:  # noqa: BLE001 —— 读不到就当从 0 开始，只是错开一次
                base = 0
            _ROUND_SEQ = base
        _ROUND_SEQ += 1
        return _ROUND_SEQ


def next_round_no_shared(session, redis=None) -> int:
    """跨进程轮次号。**Redis 可用就用 Redis 的全局序列**，否则回落进程内。

    Redis 序列**不会与进程内的基线对齐**——第一次用 Redis 时它是 1，
    而进程内的基线是 `task_runs` 的行数（已有很多轮）。**两者混用会让轮次号回退**，
    于是「按 `round_no % N` 错开」在切换那一刻会重排一次（多采几台，不漏）。
    **这可以接受，但要知道**：错开在切换点会抖一下。
    """
    if redis is not None:
        value = next_round_seq(redis)
        if value is not None:
            return value
    return next_round_no(session)


def tiers_for_switch(switch_id: int, round_no: int, done: str | None,
                     *, force_t4: bool = False) -> tuple[str, ...]:
    """这台设备本轮要采哪些档位。

    规则两条：
    ① **到点的档**（`tiers_due`）——按 `switch_id` 错开，每轮只有约
       `总台数 / N` 台要采那一档。
    ② **从没试过的档**——新登记的设备必须有一份完整数据（接口表、ARP、LLDP、
       序列号），否则台账是空的。**这一条不能靠现有数据判断**（ARP 那档只有
       6 台有回填、LLDP 那档有 3 台本来就没有邻居），所以用
       `switches.side_tiers_done` 记「试过了哪些档」。

    `done` 是逗号分隔的档位名。**记的是「试过」不是「成功」**：
    试过但没走完的档位仍按自己的 N 轮重试，不会每轮都试。
    """
    seen = {item.strip() for item in (done or "").split(",") if item.strip()}
    due = tiers_due(round_no, switch_id)
    out = list(due)
    # 有未释放 isolate 记录的台**每轮**都要 PVID：`block_effect` 的唯一运行态，
    # 按 T4（60 轮）等它就等于让隔离态三个小时不可判。
    if force_t4 and "T4" not in out:
        out.append("T4")
    for label, _every, _names in SIDE_TIERS:
        if label not in seen and label not in out:
            out.append(label)
    return tuple(out)


def mark_tiers_done(current: str | None, labels) -> str:
    """把本轮试过的档位并进已试集合（只增不减）。"""
    seen = [item.strip() for item in (current or "").split(",") if item.strip()]
    for label in labels:
        if label not in seen:
            seen.append(label)
    return ",".join(seen)


class MemoryHostLock:
    """同一进程里一台交换机同时只跑一轮。锁不到记 drop，不当成采集失败。

    3-1 之后 `fetch` 从工人池进来，`try_acquire` 的「查-加」两步要在同一把锁里。
    **Redis 不可用时的回退**：见 `host_lock.py` 的模块说明。
    """

    def __init__(self):
        self._held: set[int] = set()
        self._lock = threading.Lock()

    def try_acquire(self, switch_id: int) -> bool:
        with self._lock:
            if switch_id in self._held:
                return False
            self._held.add(switch_id)
            return True

    def release(self, switch_id: int) -> None:
        with self._lock:
            self._held.discard(switch_id)


class DegradableHostLock:
    """**进程内锁 + Redis 锁，两层都要拿到**。

    **为什么两层都要（2026-10-22 实测发现的）**：

    - **进程内锁**挡住**同一个进程**里的两条路径同时动一台设备
      （采集轮与阻断下发都走这里）。**只靠 Redis 是不够的**——
      Redis 键在本机实测中会**偶发消失**（见下），那一刻两个进程可以同时拿到。
    - **Redis 锁**挡住**跨进程**的并发。

    **Redis 不可用时的降级（读可降级、写不可）**（§2.4 第 4 条）：

    - 采集是**只读**的。降级时最多多读一遍——浪费，但不会改设备。
    - 阻断是**写设备**的。降级时**必须拒绝下发**，否则两个副本会同时对
      同一台设备下发两条 `shutdown`。

    **★ 这台开发机的 Redis 会偶发丢键（2026-10-22 实测）**：
    `SET key val EX 75 NX` 之后 0.85 秒内键自行消失，而 Redis 端
    **没有收到任何删除命令**（MONITOR 记录只有 SET 与 GET），TTL 当时是 75 秒。
    `INFO server` 显示 `uptime_in_days=5`（没重启）、`evicted_keys=0`、
    `maxmemory_policy=noeviction`，但 `mem_fragmentation_ratio=7.39`（异常高）。
    **结论：不是本实现的 bug**（用的是标准 NX + Lua 比对），
    **但它证明「锁键存在」不能当成「锁有效」的充分证据**——
    所以取数与下发前**必须确认自己仍持有**（比对 owner），
    而这正是 `renew` 的职责：**续租失败就停止写设备**。
    """

    def __init__(self, redis_lock=None, memory_lock=None):
        self.redis_lock = redis_lock
        self.memory_lock = memory_lock or MemoryHostLock()
        self.degraded = False
        self._lock = threading.Lock()

    def try_acquire(self, switch_id: int) -> bool:
        """读侧。**两层都要拿到**：进程内的 + Redis 的（Redis 不可用时降级）。"""
        if not self.memory_lock.try_acquire(switch_id):
            return False
        if self.redis_lock is not None:
            try:
                if not self.redis_lock.try_acquire(switch_id):
                    self.memory_lock.release(switch_id)
                    return False
                return True
            except StoreDown:
                with self._lock:
                    self.degraded = True
        return True

    def try_acquire_for_write(self, switch_id: int) -> bool:
        """写侧。**Redis 不可用就拒绝**——没有跨进程锁就不能下发。"""
        if not self.memory_lock.try_acquire(switch_id):
            return False
        if self.redis_lock is None:
            self.memory_lock.release(switch_id)
            return False
        try:
            if not self.redis_lock.try_acquire(switch_id):
                self.memory_lock.release(switch_id)
                return False
            return True
        except StoreDown:
            with self._lock:
                self.degraded = True
            self.memory_lock.release(switch_id)
            return False

    def release(self, switch_id: int) -> None:
        if self.redis_lock is not None:
            try:
                self.redis_lock.release(switch_id)
            except StoreDown:
                pass
        self.memory_lock.release(switch_id)

    def renew(self, switch_id: int) -> bool:
        if self.redis_lock is not None:
            try:
                return self.redis_lock.renew(switch_id)
            except StoreDown:
                return False
        return self.memory_lock.renew(switch_id)

    def renew_failed(self, switch_id: int) -> bool:
        if self.redis_lock is not None:
            try:
                return self.redis_lock.renew_failed(switch_id)
            except StoreDown:
                return True
        return False

    def owner(self, switch_id: int) -> str:
        if self.redis_lock is not None:
            try:
                return self.redis_lock.owner(switch_id)
            except StoreDown:
                return ""
        return ""


@dataclass
class CollectRuntime:
    gate: RoundGate = field(default_factory=RoundGate)
    lock: MemoryHostLock = field(default_factory=MemoryHostLock)
    fail_counts: dict[int, int] = field(default_factory=dict)
    timeout_sec: float = COLLECT_TIMEOUT_SEC
    # **跨进程续租任务**（§2.4 第 3 条）。它是**独立线程**——
    # 执行 SNMP / Netmiko 的线程正卡在 socket 上，醒不过来。
    renewer: Renewer | None = None
    # 跨进程轮次号用的 Redis 客户端。None = 没有 Redis（回落进程内计数）。
    redis: object | None = None
    # 2026-11-05 B3-4（H-14）：待写的 2P flap 窗口。**由调用方在 commit 成功后
    # 才真正写 Redis**，否则 `LedgerRace` / `-6403` 回滚时窗口已被污染，
    # 下一轮会把「刚搬走」的 MAC 当成不该报的抖动。做成 runtime 字段而不是
    # 返回值：异常从 poll_switch 中间抛出时返回值那条路走不到调用方。
    pending_sightings: list = field(default_factory=list)
    flap_window_sec: float = 0.0
    flap_now: float = 0.0
    flap_terminal_only: bool = False


def decision_events(plan: EnforcePlan, *, hold_enqueue: bool = True) -> list[dict]:
    """判定层的出口变成告警行。

    - **`block_drift` 不在这里出**：它要按快照轮次去重，由
      `enforce_service.drift_events` 生成（格式带 `snapshot_id`）。
      这里再出一条会变成每轮重复的噪声。
    - **`already_blocked` 不出**：阻断仍在生效、本轮什么都没发生，
      每轮写一行会把 `detection_events` 灌满，真变化反而看不见。
    - `hold_enqueue=True` 时 `enqueue` 记成 `enforce_held`（判定完成、未投递）；
      真正投递时传 `False`，由执行结果写 `enforce_sent` / `enforce_failed`。
    """
    events = []
    for decision in plan.decisions:
        if decision.kind == KIND_DRIFT or decision.reason == "already_blocked":
            continue
        # 「读不到 PVID」第二次以后不再写事件（同一快照只公告一次）；判定仍跳过。
        if decision.reason == "block_effect_unknown" and not decision.detail:
            continue
        detail = decision.detail or decision.reason
        event_type = decision.reason
        if decision.kind == KIND_ENQUEUE:
            if not hold_enqueue:
                continue
            event_type = ("isolate_held"
                          if decision.requested_action == "isolate_vlan"
                          else "enforce_held")
            detail = f"{detail} 已判定、未投递".strip()
        events.append({
            "event_type": event_type[:30],
            "mac": decision.mac,
            "switch_id": decision.switch_id,
            "port_ifindex": decision.port_ifindex,
            "port_name": decision.port_name,
            "port_role": decision.port_role,
            "severity": "warning",
            "detail": detail,
            "requested_action": decision.requested_action,
            "action_taken": decision.action_taken,
        })
    return events


def _run_with_timeout(fn, timeout_sec: float, what: str):
    """在一个一次性线程里跑 `fn`，超时抛 `CollectionFailed('timeout', what)`。

    为什么每次新建一个 `max_workers=1` 的池子：`fn` 是同步的 PySNMP / Netmiko 调用，
    塞进外层工人池也没法从外面打断它；只能等它自己返回，这边先放行等待者。
    **超时后那个线程仍会跑到它自己的单包超时才退出**（`shutdown(wait=False)`），
    所以超时长度要按「单包超时 × 列数」估，不能拿它当资源回收手段。
    """
    if timeout_sec <= 0:
        raise CollectionFailed("timeout", what)
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(fn)
    try:
        return future.result(timeout=timeout_sec)
    except FuturesTimeout as exc:
        raise CollectionFailed("timeout", what) from exc
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _walk_mac(source: MacSource, switch, credentials: dict, walk_fn, timeout_sec: float):
    return _run_with_timeout(
        lambda: source.walk(
            switch.id,
            credentials=credentials,
            mac_source=switch.mac_source,
            walk_fn=walk_fn,
        ),
        timeout_sec,
        "COLLECT_TIMEOUT_SEC",
    )


def fetch_switch(switch, *, source, credentials, walk_fn, port_views, lock, timeout_sec,
                 cli_text=None, renewer=None, gate_fn=None, icmp=None, on_gate=None):
    """单台取数。锁、门控、未探测、CLI 门槛都在进 `walk` 之前处理。

    **锁的层级（§2.4，W2-2）**：优先取 Redis per-host 锁（跨进程），
    Redis 不可用时回落进程内锁——**读侧可以降级**（多读一遍只是浪费）。
    拿到锁之后登记给续租任务；**续租失败就放弃这台**，
    因为锁过期之后别的进程可能已经拿到同一台（§2.4 第 4 条）。

    **门控（§10.1、§26.2）**：拿到锁之后、取任何一列之前，先做一次
    `/usr/bin/ping` + SNMP GET `sysUpTime.0`。不通就抛带原因的
    `CollectionFailed`（终态 `unreachable` / `unreachable_snmp`），**不 walk**。
    门控结果通过 `on_gate(switch_id, GateResult)` 回传，由主线程写状态表——
    `fetch` 在工人池里跑，**这里不许碰 SQLAlchemy Session**。

    `gate_fn=None` 表示**不做门控**：只有单测直接调本函数时才允许。生产的
    唯一入口 `run_collect_round` 一定会传——**门控是每轮的硬规则，不是可选项**，
    所以「不传」必须在调用方一眼可见，而不是这里给个默认的真门控让离线测试
    意外发包。
    """
    if not lock.try_acquire(switch.id):
        raise FetchNotReady("per-host lock busy")
    tracked = renewer is not None
    if tracked:
        renewer.track(switch.id)
    try:
        if gate_fn is not None:
            gate_result = gate_fn(credentials, icmp=icmp)
            if on_gate is not None:
                on_gate(switch.id, gate_result)
            if not gate_result.passed:
                raise CollectionFailed(gate_result.reason or "unreachable",
                                       gate_result.last_error or "")
        if switch.mac_source == "cli":
            from netpulse.snmp_source import cli_fallback

            if not cli_text:
                raise FetchNotReady("CLI 原文未提供，本波不开 SSH")
            try:
                parsed = cli_fallback(cli_text, switch.firmware_version)
            except CollectionNotReady as exc:
                raise FetchNotReady(str(exc)) from exc
            return _sightings_from_names(switch.id, parsed, port_views)
        if switch.mac_source not in ("snmp", "snmp_l2mam"):
            raise FetchNotReady(f"mac_source={switch.mac_source}")
        try:
            result = _walk_mac(source, switch, credentials, walk_fn, timeout_sec)
        except CollectionNotReady as exc:
            raise FetchNotReady(str(exc)) from exc
        # **取数之后、落库之前再查一次续租**。取数本身最长 60 秒，
        # 期间锁可能已经过期——**这时候拿到的是一份「可能已经被别人采过」的数据**，
        # 拿它推进 `miss_rounds` 就是把别处的在线终端打成离线（§4.5）。
        if tracked and lock.renew_failed(switch.id):
            raise FetchNotReady("per-host lock renew failed")
        rows = [{"switch_id": switch.id, "port_ifindex": item["port_ifindex"], "mac": item["mac"]}
                for item in result.rows]
        sightings, _unknown = bind_sightings(rows, port_views)
        return sightings
    finally:
        if tracked:
            renewer.untrack(switch.id)
        lock.release(switch.id)


def _sightings_from_names(switch_id: int, parsed: list[dict], port_views):
    """CLI 原文里的端口名 -> `switch_ports` 的那一行。

    **设备打印的是短名，库里存的是 SNMP `ifName` 全名**：
    `display mac-address` 的 `Learned-From` 列是 `GE0/0/25`，
    而 `switch_ports.port_name` 是 `GigabitEthernet0/0/25`（全库同一口径，
    2469/2469 与 `ifName` 逐字相等）。2026-10-29 在 2825 真机实测：
    **只做精确匹配时 62 行一条都匹配不上**，而这一轮仍然记 `success`、
    留下 0 条 sightings —— 等于凭空把 62 条在线终端判成离线。
    所以这里用 `name_keys` 做长短名互认；**只在对上唯一一个端口时才认**，
    对上多个就放弃（不猜），一个都没对上则整轮按失败记（残表不结算）。
    """
    from netpulse.running_config import name_keys
    from netpulse.snmp_source import CollectionFailed
    from netpulse.settlement import Sighting

    by_name = {}
    by_alias: dict[str, list] = {}
    for view in port_views:
        if view.switch_id != switch_id or not view.port_name:
            continue
        by_name[view.port_name] = view
        for key in name_keys(view.port_name):
            by_alias.setdefault(key, []).append(view)

    out = []
    for row in parsed:
        view = by_name.get(row["port_name"])
        if view is None:
            matches = by_alias.get(row["port_name"]) or []
            if len(matches) != 1:
                continue
            view = matches[0]
        out.append(Sighting(
            switch_id=switch_id,
            port_ifindex=view.port_ifindex,
            port_name=view.port_name,
            role=view.role,
            mac=row["mac"],
        ))
    if parsed and not out:
        raise CollectionFailed(
            "cli_port_names",
            f"CLI 解析出 {len(parsed)} 行，但端口名一个都对不上本台 switch_ports"
            f"（例：{parsed[0]['port_name']!r}），不用残表结算")
    return out


def collect_side_blobs(switches, *, walker, credentials_for, timeout_sec: float,
                       workers: int = 1, on_progress=None, lock, renewer=None):
    """旁路列的取数段：**只走网络，不碰 Session**，返回
    `[(switch_id, blob, error, seconds)]`，顺序由 `switch_id` 决定。

    抽出来是为了能离线验两件事：① 多台并发时墙钟接近 `ΣT/W`；
    ② 一台读不回（16 列各等单包超时，真机实测 4 分钟）**只把这一台记成
    `side_walk` 跳过**，不拖住整轮、也不让 MAC 结算失败——旁路列不是结算输入。

    **★ 这一段也持 per-host 锁（D18，2026-10-29）**：W2-1 降频之后旁路列是
    `T_round` 的大头（redis 批实测 mac 中位 4.4 秒、整轮中位 10.2 秒），
    只锁 MAC 段等于护栏没盖住大头——双副本整轮重叠时的 29% busy 正是这个缺口。
    `lock` 是**必填关键字**（可以显式传 `None` 给纯调度用的离线夹具），
    这样新增调用方必须对「要不要锁」做一次有意识的选择，而不是漏传后静默失效。
    **拿不到锁按 `side_walk` 跳过**（与 mac 段的 `host_lock_busy` 同语义），
    不重试、不等待；**续租失败就不落这一台的结果**。
    """
    def one(switch):
        if on_progress is not None:
            on_progress({"switch_id": switch.id, "phase": "side"})
        started = time.monotonic()
        acquired = False
        tracked = False
        try:
            if lock is not None:
                if not lock.try_acquire(switch.id):
                    raise FetchNotReady("per-host lock busy")
                acquired = True
                if renewer is not None:
                    renewer.track(switch.id)
                    tracked = True
            blob = _run_with_timeout(
                lambda: walker(switch, credentials_for(switch)),
                timeout_sec, "SIDE_TIMEOUT_SEC",
            )
            # 与 mac 段同一条：锁可能在这段时间里过期并被别人拿走，
            # 这时这份旁路列可能已经被另一副本写过，**不再落库**。
            if tracked and lock.renew_failed(switch.id):
                raise FetchNotReady("per-host lock renew failed")
            return switch.id, blob, None, time.monotonic() - started
        except Exception as exc:                       # noqa: BLE001
            return switch.id, None, f"{type(exc).__name__}: {exc}", time.monotonic() - started
        finally:
            if tracked:
                renewer.untrack(switch.id)
            if acquired:
                lock.release(switch.id)

    size = max(1, int(workers))
    if size == 1 or len(switches) <= 1:
        return [one(switch) for switch in switches]
    with ThreadPoolExecutor(max_workers=min(size, len(switches)),
                            thread_name_prefix="collect-side") as pool:
        return sorted(pool.map(one, switches), key=lambda item: item[0])


def load_read_targets(targets, outcome) -> list:
    """本轮要读负载的台：**只取门控通过且 MAC 采成功**的（V7 §26.6）。

    连基础列都答不上的台，再补两列只会把单包超时加进整轮，读回来的还是 0 行。
    抽成函数是因为这条过滤**只在 `LOAD_POLL_ENABLED=1` 的那条分支里跑到**，
    留在 `run_collect_round` 内部就永远没有测试会走到它。
    """
    if outcome is None:
        return []
    return [switch for switch in targets
            if outcome.terminals.get(switch.id) == "success"]


def collect_loads(switches, *, credentials_for, runtime, workers: int,
                  round_no: int | None, on_progress=None,
                  read_fn=None) -> tuple[dict, dict]:
    """读 CPU / 内存两列（V7 §26.6，阶段 P4）。

    **开关关着时调用方就不会走到这里**（`status_probe.load_poll_enabled()`），
    所以这个函数本身不再判开关——判两次会有「一处改了另一处没改」的漂移。

    取数复用旁路列那一段的**同一套调度**（`collect_side_blobs`）：工人池、
    per-host 锁、续租检查、单台超时全都在那里，而这三样正是负载读需要的全部护栏
    （D18：读列的取数段必须在锁里）。**只把入池的台换成「本轮该读负载的那几台」**，
    判据是 `round_no % N == switch_id % N`（与 §4.3.9 的档位同一个错开式）。

    返回 `(loads, report)`。`loads[switch_id]` 是 `read_load()` 的原样返回；
    **读失败也要有一条**（`{"enabled": True, "cpu": None, "mem": None, "reason": ...}`），
    因为「试过而没读到」在页面上是「未采到」，与「这轮没试」（保留旧值）是两件事。
    """
    from netpulse.status_probe import load_rounds_due

    read_load = read_fn or status_probe.read_load
    due = [switch for switch in switches
           if load_rounds_due(round_no, switch.id)]
    report = {"attempted": len(due), "every": status_probe.load_every_rounds(),
              "round_no": round_no, "failed": 0, "error": None}
    if not due:
        return {}, report

    def _walker(switch, credentials):
        if credentials is None:
            raise FetchNotReady("load_no_credentials")
        return read_load(credentials)

    walked = collect_side_blobs(
        due, walker=_walker, credentials_for=credentials_for,
        timeout_sec=runtime.timeout_sec, workers=workers, on_progress=on_progress,
        lock=runtime.lock, renewer=runtime.renewer,
    )
    loads: dict[int, dict] = {}
    seconds_by_switch: dict[str, float] = {}
    errors_by_switch: dict[str, str] = {}
    for switch_id, blob, error, seconds in walked:
        seconds_by_switch[str(switch_id)] = round(seconds, 3)
        if error is not None:
            report["failed"] += 1
            errors_by_switch[str(switch_id)] = error
            # 试过但整个失败了（锁忙 / 超时 / 抛错）：写成「未采到」，
            # 不把上一轮的数字留在一个「刚刚读失败」的台面上。
            loads[switch_id] = {"enabled": True, "cpu": None, "mem": None,
                                "entity": None, "reason": "load_walk_failed"}
        else:
            loads[switch_id] = blob or {"enabled": True, "cpu": None, "mem": None,
                                        "entity": None, "reason": "empty_load"}
    report["seconds"] = seconds_by_switch
    if errors_by_switch:
        report["errors"] = errors_by_switch
    return loads, report


def apply_side_columns(session, switch_id: int, blob: dict | None, *, now: datetime) -> dict:
    """接口、SVI、ARP、LLDP、整机序列号。某一列残了就跳过这一列，不把 MAC 轮打成失败。"""
    report = {
        "if_rows": 0, "svi_rows": 0, "pvid_rows": 0,
        "arp_conflicts": 0, "arp_filled": 0,
        "lldp_rows": 0, "lldp_unrecognized": 0, "skipped": [], "serial": None,
    }
    if not blob:
        return report
    try:
        interfaces = parse_if_table(blob)
    except ColumnIncomplete as exc:
        report["skipped"].append(exc.name)
        interfaces = []
    report["if_rows"] = _update_ports(session, switch_id, interfaces, blob, now)
    report["svi_rows"] = _replace_svis(session, switch_id, interfaces, now)
    # 实时 PVID（2026-11-19，P3）：映射列与 PVID 列**必须同一次都完整**才写；
    # 列残 / 本轮 T4 没采 → 保留旧值，不写 NULL。
    try:
        bridges = parse_bridge_ifindex(blob)
        pvid_rows = parse_pvid(blob, bridges)
        report["pvid_rows"] = _update_pvids(session, switch_id, pvid_rows, now)
    except ColumnIncomplete as exc:
        report["skipped"].append(exc.name)
    try:
        arp_rows, conflicts = parse_arp(blob)
        report["arp_conflicts"] = len(conflicts)
        report["arp_filled"] = _fill_arp_ips(session, switch_id, arp_rows, conflicts, now)
        for conflict in conflicts:
            session.add(DetectionEvent(
                event_type="ip_mac_conflict",
                ip_address=conflict["ip"],
                switch_id=switch_id,
                source_channel="collect",
                severity="warning",
                detail="arp_table macs=" + ",".join(conflict["macs"]),
                created_at=now,
            ))
    except ColumnIncomplete as exc:
        report["skipped"].append(exc.name)
    try:
        neighbors = parse_lldp(blob)
    except ColumnIncomplete as exc:
        report["skipped"].append(exc.name)
        neighbors = None
    if neighbors is not None:
        report["lldp_unrecognized"] = sum(1 for item in neighbors if item.get("remote_port_unrecognized"))
        report["lldp_rows"] = _replace_lldp(session, switch_id, neighbors, now)
    # 整机序列号：只有 chassis 行的号才写（判据见 parse_entity_serial）。
    # 列残只记 skipped、空表与无 chassis 行返回 None——三者都**不动原值**，
    # 与 model / firmware「不用 None 覆盖」是同一条纪律。
    try:
        serial = parse_entity_serial(blob)
    except ColumnIncomplete as exc:
        report["skipped"].append(exc.name)
        serial = None
    if serial is not None:
        report["serial"] = serial
        if session is not None:
            switch = session.get(Switch, switch_id)
            if switch is not None and serial != (switch.serial_number or "").strip():
                switch.serial_number = serial
    return report


def _update_ports(session, switch_id: int, interfaces: list[dict], blob: dict, now) -> int:
    """新建或刷新端口。不从 `blob` 里的 PVID 写 `access_vlan` / `native_vlan`。

    `link_type` 还没从 `port link-type` 读到。按列上已有的 `access` 决定写哪一列，
    会把没采到的链路类型说成 access，再把 trunk 的 PVID 写进 `access_vlan`。

    **聚合口（`Eth-Trunk<N>` / `Bridge-Aggregation<N>`）也建行**（2026-10-26，W3-4）。
    它们过去被 `port_kind` 判成 `skip`，端口表里没有行 → `settle` 拿不到 `role`，
    干道上的 MAC 就被当成「终端位置」，白名单的「所在交换机 IP」落到汇聚/网关交换机。
    建行的目的只是**让名字存在**，`role` 一律 `unknown`（采集不写角色，V7 §5.2）；
    挡阻断靠 `enforce_plan.is_access_port` 对聚合口的显式排除。
    """
    del blob
    if session is None or not interfaces:
        return 0
    touched = 0
    # 一次批查本台全部端口，建 `(switch_id, port_ifindex) -> port` 字典（§30.28 D4）：
    # 原来每个接口一条 `select(...).one_or_none()`，接口多时是 N+1。
    ifindices = [row["port_ifindex"] for row in interfaces
                 if port_kind(row["port_name"]) in ("port", "aggregate")]
    existing = {
        port.port_ifindex: port
        for port in session.scalars(select(SwitchPort).where(
            SwitchPort.switch_id == switch_id,
            SwitchPort.port_ifindex.in_(ifindices)))}
    for row in interfaces:
        if port_kind(row["port_name"]) not in ("port", "aggregate"):
            continue
        port = existing.get(row["port_ifindex"])
        comment = (row.get("description") or "").strip() or None
        if port is None:
            port = SwitchPort(
                switch_id=switch_id,
                port_ifindex=row["port_ifindex"],
                port_name=row["port_name"],
                role="unknown",
                link_type=None,
                description=comment,
                admin_status=row["admin_status"],
                oper_status=row["oper_status"],
                last_poll_time=now,
            )
            session.add(port)
        else:
            port.port_name = row["port_name"] or port.port_name
            # 别名列没走完时，不清掉已经记下的真注释。只把「注释其实是端口名」清掉。
            #
            # **描述列本轮没采时（降频，W2-1）两个描述列都没有值**——
            # 这时**必须原样保留**已有描述：「这轮没问」不等于「设备上没有」，
            # 清掉会让运维每隔几轮就丢一次端口注释。
            if row.get("alias_known") or row.get("descr_known"):
                if row.get("alias_known") or comment:
                    port.description = comment
                elif port_comment(port.port_name, port.description) is None:
                    port.description = None
            port.admin_status = row["admin_status"]
            port.oper_status = row["oper_status"]
            port.last_poll_time = now
        touched += 1
    return touched


def _update_pvids(session, switch_id: int, rows: list[dict], now) -> int:
    """把本轮采到的实时 PVID 写到现有端口行。**只更新，不建行**（端口行由 T0 的接口表建）。

    `pvid` 与 `pvid_observed_at` 同一次写入——否则会出现「值换了但时间没换」，
    而 `block_effect` 的新鲜度判据读的正是时间。
    """
    if session is None or not rows:
        return 0
    wanted = {row["port_ifindex"]: row["pvid"] for row in rows
              if row.get("port_ifindex") is not None}
    if not wanted:
        return 0
    ports = session.scalars(select(SwitchPort).where(
        SwitchPort.switch_id == switch_id,
        SwitchPort.port_ifindex.in_(list(wanted)))).all()
    for port in ports:
        port.pvid = wanted[port.port_ifindex]
        port.pvid_observed_at = now
    return len(ports)


def _replace_svis(session, switch_id: int, interfaces: list[dict], now) -> int:
    """只从 Vlanif 接口名写 VLAN 号。静态 VLAN 名不进这张表。"""
    if session is None:
        return 0
    want = {vid for row in interfaces if (vid := svi_vlan_id(row["port_name"])) is not None}
    if not interfaces:
        return 0
    existing = list(session.scalars(select(SwitchSvi).where(SwitchSvi.switch_id == switch_id)))
    have = {row.vlan_id: row for row in existing}
    for vlan_id, row in have.items():
        if vlan_id not in want:
            session.delete(row)
    for vlan_id in want:
        if vlan_id in have:
            have[vlan_id].collected_at = now
        else:
            session.add(SwitchSvi(switch_id=switch_id, vlan_id=vlan_id, collected_at=now))
    return len(want)


#: ARP 回填一次锁多少行台账。台账行的加锁顺序**必须与
#: `collect_store.ledger_rows_locked()` 一致（按 `mac_address`）**，
#: 分块只是把 `IN (...)` 切短，块内与块间都按同一个升序走。
ARP_LEDGER_LOCK_CHUNK = 500


def _fill_arp_ips(session, switch_id: int, rows: list[dict], conflicts: list[dict], now) -> int:
    """同一 MAC 在这张 ARP 里只有一个 IP 才回填。冲突 IP 不选边。

    **★ 加锁形状（2026-11-04，容量整改 P1）**：一次取、按 `mac_address` 排序 `FOR UPDATE`、
    在内存里批改。改之前这里是「按 ARP 的行序逐条无锁 `SELECT` 再 `UPDATE ip_observed_at`」，
    而 `persist_switch` 那条路径走 `ledger_rows_locked()`（**按 `mac_address` 排序加锁**）——
    两个入口两种顺序，10 个 prefork 进程并发时就是达梦 `-6403` 死锁
    （实测近 12 小时 32 次，每次整台回滚、连 `task_runs` 一行都不留）。
    **不要改成按 `id` 或按 ARP 行序排**：那只是把死锁换个方向。以后要动这个顺序，
    两处一起动（回归用例 `test_deadlock_retry.py` 钉着同一顺序）。

    顺带的收益：N 次 `SELECT` 变成 `⌈N/500⌉` 次。
    """
    if session is None:
        return 0
    blocked = {item["ip"] for item in conflicts}
    by_mac: dict[str, set[str]] = {}
    for row in rows:
        if row["ip"] in blocked:
            continue
        by_mac.setdefault(row["mac"], set()).add(row["ip"])
    # 「同一 MAC 多 IP 不选边」这条规则原样保留，只是从循环里挪到候选表上
    single = {mac: next(iter(ips)) for mac, ips in by_mac.items() if len(ips) == 1}
    if not single:
        return 0
    macs = sorted(single)
    filled = 0
    for start in range(0, len(macs), ARP_LEDGER_LOCK_CHUNK):
        chunk = macs[start:start + ARP_LEDGER_LOCK_CHUNK]
        # 台账里不存在的 MAC 自然不在结果里（旧写法是逐条 `one_or_none()` 跳过）
        for ledger in session.scalars(
            select(DeviceLedger)
            .where(DeviceLedger.mac_address.in_(chunk))
            .order_by(DeviceLedger.mac_address)
            .with_for_update()
        ):
            ip = single.get(ledger.mac_address)
            if ip is None:
                continue
            if ledger.ip_address not in (None, "", ip) and ledger.current_switch_id != switch_id:
                continue
            ledger.ip_address = ip
            ledger.ip_source = "snmp" if ledger.current_switch_id == switch_id else "l3_reverse"
            ledger.ip_observed_at = now
            filled += 1
    return filled


def _match_neighbor(session, switch_id: int, sys_name: str | None) -> int | None:
    """sysName 与在册交换机名称精确对齐。重名或空名不猜。"""
    name = (sys_name or "").strip()
    if session is None or not name:
        return None
    rows = session.execute(select(Switch.id, Switch.name).where(Switch.name == name)).all()
    ids = [row[0] for row in rows if row[0] != switch_id]
    if len(ids) != 1:
        return None
    return int(ids[0])


def _neighbor_name_map(session, switch_id: int, names: list[str]) -> dict[str, int | None]:
    """一次查询所有邻居 sysName 的在册匹配（§30.28 D4）：原来每个邻居一条
    `select(Switch.id, Switch.name).where(name == ...)`，邻居多时是 N+1。

    返回 `name -> matched_switch_id`（None = 重名 / 空名 / 无唯一匹配，不猜）。
    """
    cleaned = {(n or "").strip() for n in names}
    cleaned.discard("")
    if session is None or not cleaned:
        return {n: None for n in names}
    rows = session.execute(
        select(Switch.id, Switch.name).where(Switch.name.in_(cleaned))).all()
    by_name: dict[str, list[int]] = {}
    for sid, name in rows:
        if sid != switch_id:
            by_name.setdefault(name, []).append(sid)
    result: dict[str, int | None] = {}
    for name in cleaned:
        ids = by_name.get(name, [])
        result[name] = int(ids[0]) if len(ids) == 1 else None
    return result


def _replace_lldp(session, switch_id: int, neighbors: list[dict], now) -> int:
    if session is None:
        return len(neighbors)
    existing = list(session.scalars(select(LldpNeighbor).where(LldpNeighbor.switch_id == switch_id)))
    for row in existing:
        session.delete(row)
    # 先落删除，再插新行。否则旧行还在，唯一约束会把这一台整表替换打成失败。
    if existing:
        session.flush()
    # 一次查全部邻居名（§30.28 D4）。
    name_map = _neighbor_name_map(
        session, switch_id, [item.get("remote_sys_name") for item in neighbors])
    kept = 0
    seen = set()
    for item in neighbors:
        chassis = item["remote_chassis_id"] or ""
        key = (item["local_port_ifindex"], chassis)
        if key in seen:
            continue
        seen.add(key)
        sys_name = (item.get("remote_sys_name") or "").strip()
        session.add(LldpNeighbor(
            switch_id=switch_id,
            local_port_ifindex=item["local_port_ifindex"],
            remote_sys_name=item["remote_sys_name"] or None,
            remote_chassis_id=item["remote_chassis_id"] or None,
            remote_port_desc=item["remote_port_desc"] or None,
            remote_port_id=item.get("remote_port_id") or None,
            matched_switch_id=name_map.get(sys_name),
            collected_at=now,
        ))
        kept += 1
    return kept


def refresh_lldp_neighbors(session, switch_id: int, credentials: dict, now) -> dict:
    """重读 LLDP 并整表替换。ifName 没走完就不删旧行。"""
    from netpulse.collect_columns import ColumnIncomplete, parse_lldp, walk_lldp_link

    blob = walk_lldp_link(credentials)
    if not (blob.get("if_name") or {}).get("completed"):
        return {"ok": False, "reason": "if_name"}
    try:
        neighbors = parse_lldp(blob)
    except ColumnIncomplete as exc:
        return {"ok": False, "reason": exc.name}
    rows = _replace_lldp(session, switch_id, neighbors, now)
    mapped = sum(1 for item in neighbors if item.get("local_port_ifindex") is not None)
    return {"ok": True, "rows": rows, "mapped": mapped}


def assemble_round(targets, *, ports, ledger, authorized, fetch, runtime: CollectRuntime,
                   now: datetime, period_sec: int = 60, policies=(), firmware_by_switch=None,
                   round_id: str | None = None, workers: int = 1,
                   open_blocks=None, block_effect=None, drift_announced=None,
                   config_names=None, effect_unknown_announced=None,
                   order=None, settle_fn=None, held_ports=None,
                   isolate_fn=None):
    """不碰数据库的一轮。`fetch(switch)` 抛 `FetchNotReady` / `CollectionFailed`。

    `workers` 是**同时取数的设备数**（§2.5 的 `W`）。默认 1 = 原来的串行语义，
    离线单测不因为并发变得不确定。
    `config_names` —— `{switch_id: 配置原文的接口块名集合}`，由有 session 的调用方从
    `config_backups` 取（`services.latest_config_block_names`）。**本函数不碰库**，所以只透传。
    它决定判定层要不要校验「端口名进不进得了接口视图」（§5.1 端口名自检）。
    `isolate_fn(outcome, keyed_ports) -> (decisions, held_ports)` 在**结算之后**调用，
    给阶段 2 求值用（P5）；`held_ports` 与调用方传入的合并后交给 `plan_round`——
    这些端口普通策略不再投递。回调由调用方提供，本函数仍不碰库。
    """
    if runtime.gate.current is not None and not runtime.gate.current.ready():
        return {"dispatched": False, "reason": "round_busy",
                "round_id": runtime.gate.current.round_id}
    ids = {switch.id for switch in targets}
    if not ids:
        return {"dispatched": False, "reason": "no_switches"}
    # 手工触发时由调用方给号，便于先返回给界面再等结果（计划 2-2）。
    round_id = round_id or now.strftime("%Y%m%dT%H%M%S%f")
    barrier = start_round(runtime.gate, round_id, ids)
    by_id = {switch.id: switch for switch in targets}

    def _fetch(switch_id: int):
        return fetch(by_id[switch_id])

    outcome = run_round(
        barrier, fetch=_fetch, ledger=ledger, period_sec=period_sec,
        whitelisted=authorized, ports=ports, workers=workers, order=order,
        settle_fn=settle_fn,
    )
    # 连续失败计数**只是指标**：不参与投递，也没有「到几次就不试」的阈值（§10.1）。
    for switch_id, kind in outcome.terminals.items():
        runtime.fail_counts[switch_id] = _next_fail_count(
            runtime.fail_counts.get(switch_id, 0), kind)
    plan = EnforcePlan()
    isolate_decisions: list = []
    held = set(held_ports or ())
    if outcome.settled is not None:
        keyed = {}
        for port in ports:
            state = PortState(
                switch_id=port.switch_id,
                port_ifindex=port.port_ifindex,
                role=port.role,
                mac_count_threshold=getattr(port, "mac_count_threshold", 5),
                suspect_cascade=outcome.settled.cascade.get(
                    (port.switch_id, port.port_ifindex),
                    getattr(port, "suspect_cascade", False),
                ),
                enforce_suppressed=getattr(port, "enforce_suppressed", False),
                link_type=getattr(port, "link_type", None),
                allowed_vlans=getattr(port, "allowed_vlans", None),
                # B3-3：阻断效果判据要跟着端口一起走，不能在半路丢掉。
                admin_status=getattr(port, "admin_status", None),
                access_vlan=getattr(port, "access_vlan", None),
                pvid=getattr(port, "pvid", None),
                pvid_observed_at=getattr(port, "pvid_observed_at", None),
            )
            keyed[(port.switch_id, port.port_ifindex)] = state
        # 阶段 2 必须在**结算之后**求值（计划 P5 接线顺序第 1–2 步）：
        # 它要看本轮 `settled` 的 sighting、`cascade` 与 `mac_flap` 事件，
        # 而不是取数前那份端口快照。回调由调用方提供（本函数不碰库）。
        if isolate_fn is not None:
            isolate_decisions, extra_held = isolate_fn(outcome, keyed)
            held |= set(extra_held or ())
        plan = plan_round(
            outcome.settled.events,
            ports=keyed,
            policies=policies,
            open_blocks=open_blocks or {},
            block_effect=block_effect or {},
            drift_announced=drift_announced or (),
            effect_unknown_announced=effect_unknown_announced or (),
            admission_exempt={
                switch.id for switch in targets if getattr(switch, "admission_exempt", False)
            },
            config_names=config_names,
            held_ports=held,
        )
    return {
        "dispatched": True,
        "reason": "dispatched",
        "round_id": round_id,
        "outcome": outcome,
        "plan": plan,
        "isolate_decisions": isolate_decisions,
        "held_ports": held,
        "events": decision_events(plan),
    }


def read_cli_mac_text(switch, *, keys, conn_timeout: int = 15,
                      read_timeout: int = 45) -> str:
    """CLI 回退的默认取数：**先过固件门槛，再开 SSH**。见 V7 §4.3。

    先判固件再连：V600 与空固件在 `parse_cli_mac` 里本来就会被拒，但**先连再拒**
    等于白占一个 VTY、白等一次连接超时。门槛判断只读字段，不碰设备。
    拒绝一律抛 `FetchNotReady`（终态 `drop`）——「我们没准备好采它」不是采了失败。
    """
    from netpulse.cli_mac import CLI_GATE_FIRMWARES, V600_BLOCKED

    firmware = switch.firmware_version
    if not firmware or firmware == V600_BLOCKED or firmware not in CLI_GATE_FIRMWARES:
        raise FetchNotReady(
            f"固件 {firmware or '(空)'} 未通过 CLI 回退门槛，本波不开 SSH")
    from netpulse.mac_probe import read_mac_text
    from netpulse.services import _probe_credentials

    credentials = _probe_credentials(keys, switch)
    return read_mac_text(credentials, conn_timeout=conn_timeout,
                         read_timeout=read_timeout)


def cli_text_for(switch, *, cli_text_fn, walk_fn, column_fn, keys):
    """这一台要不要读 CLI 原文。**只对 `mac_source='cli'` 的设备返回非空。**

    为什么单独抽出来：SNMP 设备调一下 `cli_text_fn` 就等于全网点亮 VTY，
    `K_ssh` 立刻失控（AGENTS.md「并发度分两项」）。这条规则必须能单测，
    不能只写在 `run_collect_round` 的闭包里——那里要连库才能跑到。
    """
    if switch.mac_source != "cli":
        return None
    if cli_text_fn is not None:
        return cli_text_fn(switch)
    if walk_fn is not None or column_fn is not None:
        # 注入了取数函数 = 单测 / 离线回放，**不真连设备**。
        return None
    return read_cli_mac_text(switch, keys=keys)


def _dispatch_enforce(session, plan, *, targets, policies, firmware, open_blocks,
                      keys, now, mode: str, channel_for=None, lock=None,
                      renewer=None, trigger: str = "periodic",
                      request_id: str | None = None) -> dict:
    """把 `enqueue` 决策送进执行器。**只在 `mode != 'off'` 时调用。**

    两种投递方式：
    - `ENFORCE_DISPATCH=inline`（默认）：在采集线程里直接执行。好处是不依赖 Redis；
      坏处是 SSH 的几十秒会挂在采集轮里。**只适合少量端口**。
    - `ENFORCE_DISPATCH=celery`（仅 `apply`）：序列化决策后投 `enforce` 队列。
      决策里**不含凭证**，任务按 `switch_id` 从库里解密。

    `dry_run` 永远走 inline：它只是读配置、不写设备，没有理由再排一次队。

    **per-host 锁（§2.4，W2-2）**：**按设备分组**，逐组拿锁再执行。
    - `dry_run`（只读配置）用**读侧锁**（Redis 不可用时可降级）。
    - `apply`（写设备）用**写侧锁**，**不降级**——没有跨进程锁就不能下发
      （否则两个副本会同时对同一台设备下发两条 `shutdown`）。
    - 拿不到锁的设备这轮**不下发**，并记一条 `enforce_skipped` 事件——
      **「没下发」必须能看出来**，否则运维会问「为什么这轮没拦」。
    """
    from netpulse import enforce_service

    decisions = plan.enqueue
    if not decisions:
        return {"mode": mode, "results": [], "sent": 0, "dry_run": 0,
                "failed": 0, "skipped": 0}
    if mode == "apply" and os.environ.get("ENFORCE_DISPATCH", "inline") == "celery":
        from netpulse.celery_app import enforce_round_task

        payloads = [
            enforce_service.decision_payload(
                decision,
                firmware=firmware.get(decision.switch_id),
                request_id=request_id,
                trigger=trigger,
            )
            for decision in decisions
        ]
        enforce_round_task.delay(payloads)
        return {"mode": "apply", "dispatch": "celery", "queued": len(payloads)}
    pool = None
    if channel_for is None:
        if keys is None:
            # 没有主密钥就解不出 SSH 凭证。**记下来，不要静默跳过**：
            # 「策略配了、却一条命令都没发」必须能从轮次结果里看出来。
            return {"mode": mode, "results": [], "sent": 0, "dry_run": 0,
                    "failed": 0, "skipped": len(decisions), "reason": "no_credentials"}
        pool = enforce_service.ChannelPool(targets, keys=keys)
        channel_for = pool
    context = enforce_service.EnforceContext(
        session=session,
        open_blocks=open_blocks,
        firmware_by_switch=firmware,
        operator="system:collect",
        now=now,
        dry_run=(mode == "dry_run"),
        trigger=trigger,
        request_id=request_id,
    )
    try:
        if lock is None:
            outcome = enforce_service.run_enforce(
                decisions, channel_for=channel_for, context=context)
        else:
            outcome = _enforce_with_host_lock(
                decisions, channel_for=channel_for, context=context,
                lock=lock, renewer=renewer, mode=mode)
    finally:
        if pool is not None:
            pool.close()
    persist_decision_events(session, enforce_service.outcome_events(outcome), now=now)
    return outcome


def _tally(results: list[dict]) -> dict:
    """把结果清单数成 `run_enforce` 那套计数字段。

    **形状必须与 `enforce_service.run_enforce` 的返回值一致**（2026-10-27 修）：
    调用方 `_dispatch_enforce` 之后要把这个 dict 交给 `outcome_events(outcome)`，
    而它逐条读 `item.get(...)`。以前这里 `results.extend(run_enforce(...))` 直接把
    **dict 的键（字符串）** 当结果追加，`outcome_events` 一读 `"mode".get(...)`
    就抛 `AttributeError`，整个轮的落库事务被回滚——
    设备上的命令已经发了，库里却一条 `block_records` 都没有，等于
    「端口被关、库无记录」，既核不了也解除不了。**这条路径当时没有任何测试覆盖**。
    """
    from netpulse.enforce_exec import RESULT_DRY_RUN, RESULT_SUCCESS

    sent = sum(1 for r in results if r.get("result") in (RESULT_SUCCESS, "degraded"))
    dry = sum(1 for r in results if r.get("result") == RESULT_DRY_RUN)
    failed = sum(1 for r in results if r.get("result") == "failed")
    return {"sent": sent, "dry_run": dry, "failed": failed,
            "skipped": len(results) - sent - dry - failed}


def _enforce_with_host_lock(decisions, *, channel_for, context, lock, renewer, mode):
    """按设备分组执行，每组先拿 per-host 锁（§2.4，W2-2）。

    **拿不到锁的那组不下发**，记成 `result='skipped'` + `reason='host_lock_busy'`。
    `outcome_events` 认得 `skipped`，会写成一条 `enforce_skipped` 事件行——
    「因为别的进程正在动这台设备所以这轮没拦」是**正常结果，但必须留痕**。

    返回值的形状与 `enforce_service.run_enforce` **完全一致**（见 `_tally`）。
    """
    from netpulse import enforce_service

    grouped: dict[int, list] = {}
    for decision in decisions:
        grouped.setdefault(decision.switch_id, []).append(decision)
    results = []
    for switch_id in sorted(grouped):
        group = grouped[switch_id]
        acquired = (lock.try_acquire_for_write(switch_id) if mode == "apply"
                    else lock.try_acquire(switch_id))
        if not acquired:
            for decision in group:
                results.append({
                    "switch_id": decision.switch_id,
                    "port_ifindex": decision.port_ifindex,
                    "port_name": decision.port_name,
                    "mac": decision.mac,
                    "requested_action": decision.requested_action,
                    "action_taken": decision.action_taken,
                    "result": "skipped",
                    "reason": "host_lock_busy",
                    "detail": "这台设备正被另一个会话占用（per-host 锁），本轮不下发",
                    "commands": (),
                    "snapshot_id": None,
                    "block_record_id": None,
                })
            continue
        tracked = renewer is not None
        if tracked:
            renewer.track(switch_id)
        try:
            # **下发之前再查一次续租**（§2.4 第 4 条「续租失败就停止写设备」）。
            # 锁过期之后别的进程可能已经拿到同一台——这时候再下发就是
            # **两台设备同时被写**。所以这里必须先停。
            if tracked and lock.renew_failed(switch_id):
                for decision in group:
                    results.append({
                        "switch_id": decision.switch_id,
                        "port_ifindex": decision.port_ifindex,
                        "port_name": decision.port_name,
                        "mac": decision.mac,
                        "requested_action": decision.requested_action,
                        "action_taken": decision.action_taken,
                        "result": "skipped",
                        "reason": "host_lock_renew_failed",
                        "detail": "per-host 锁续租失败，停止下发（§2.4 第 4 条）",
                        "commands": (),
                        "snapshot_id": None,
                        "block_record_id": None,
                    })
                continue
            # `run_enforce` 返回的是 **dict**（`{"mode", "results", "sent", ...}`），
            # 不是列表——取它的 `results` 那一段再拼（以前直接把 dict 喂给 extend，
            # 拼进去的是键名，见 `_tally` 的注释）。
            outcome = enforce_service.run_enforce(
                group, channel_for=channel_for, context=context)
            results.extend(outcome["results"])
        finally:
            if tracked:
                renewer.untrack(switch_id)
            lock.release(switch_id)
    return {"mode": "dry_run" if context.dry_run else "apply",
            "results": results, **_tally(results)}


def dispatch_order(session, switch_ids, *, rounds: int = 5) -> list[int]:
    """投递顺序（LPT，长的先派）：按**最近若干轮的逐台耗时取中位**降序。

    为什么改顺序：W2-5 那 16 秒固定开销里真固定开销只有 3.36 秒，其余是
    **负载不均**（§2.5.3 更正框）——按 `switch_id` 派发时慢台可能排到最后，
    尾部剩一台孤零零地跑，`W` 个工人位有 `W-1` 个空转。慢台先派能压掉这块。

    **排序键只用已有数据**：`task_runs.message.per_switch_sec`（`{"sid": {"mac", "side"}}`，
    `record_round` 每轮都写），不新增表、不多连一次设备。
    **缺历史的台按已知台的中位耗时处理**——不假设它快（排最后会让它变成新的尾部），
    也不假设它慢（排最前会挤掉真正该先跑的）。取中位而不是均值：
    `n=5` 时一个离群轮（设备重启、链路闪断）就能把均值拉偏。
    `rounds<=0` 或无历史时退回原序，调用方不必判断。
    **只认覆盖了本轮目标一半以上的轮次**：`task_runs` 里混着单台探针轮
    （P0-3 对账、手工复核），拿它们当历史会让绝大多数台「没历史」，
    LPT 静默退化成按 id 排。

    口径纪律（§2.5.3）：`mac` 与 `side` 两段各自计时，这里相加只是**排序用的权重**，
    不是 `T_round` 的对外口径，也不进任何 P95 表。
    """
    wanted = list(switch_ids)
    if rounds <= 0 or not wanted:
        return wanted
    from netpulse.models import TaskRun
    from netpulse.task_runs import ROUND_TASK

    rows = session.scalars(
        select(TaskRun)
        .where(TaskRun.task_name == ROUND_TASK)
        .order_by(TaskRun.id.desc())
        .limit(max(1, int(rounds)))
    ).all()
    # **单台探针轮不能当历史**：`task_runs` 里混着手工对账 / P0 探针留下的 1 台轮次，
    # 只按最近 N 条取会让「除那一台外全都没历史」——LPT 退化成按 id 排，且没人看得出来。
    # 判据是「这一轮覆盖了本轮目标的一半以上」，不是绝对台数：
    # 小规模部署（5 台）与 77 台用同一个比例。
    minimum = max(1, len(wanted) // 2)
    samples: dict[int, list[float]] = {}
    for row in rows:
        try:
            message = json.loads(row.message or "{}")
        except ValueError:
            continue
        per_switch = message.get("per_switch_sec") or {}
        if len(per_switch) < minimum:
            continue
        for key, value in per_switch.items():
            if not isinstance(value, dict):
                continue
            try:
                switch_id = int(key)
            except (TypeError, ValueError):
                continue
            parts = [float(value[name]) for name in ("mac", "side")
                     if isinstance(value.get(name), (int, float))]
            if parts:
                samples.setdefault(switch_id, []).append(sum(parts))
    if not samples:
        return wanted
    history = {switch_id: statistics.median(values)
               for switch_id, values in samples.items()}
    fallback = statistics.median(history.values())
    return sorted(wanted, key=lambda switch_id: (-history.get(switch_id, fallback),
                                                 switch_id))


DISPATCH_ENFORCE = "dispatch"
HELD_BY_ROUND_LOCK = "held_by_round_lock"
HELD_BY_HOST_LOCK = "held_by_host_lock"
SKIP_ENFORCE = "skip"


def enforce_dispatch_decision(*, execute_mode: str, has_enqueue: bool,
                              round_lock=None, host_renew_failed: bool = False) -> str:
    """这一轮到底要不要把 `enqueue` 交给执行器。抽成函数是为了**能被单测打到**：
    它原来只是 `run_collect_round` 里的一个 `if`，而那段只有连着达梦跑一整轮才走到，
    与 2026-10-29「`load_inputs` 漏搬 trunk 列、护栏静默失效而单测还全绿」是同一类形状。

    | 返回 | 含义 |
    |---|---|
    | `dispatch` | 执行模式开着、本轮有 `enqueue`、轮次锁仍然在手 → 交给执行器 |
    | `held_by_round_lock` | **本轮该下发但轮次锁续租失败** → 一条命令都不发（§2.4 第 4 条） |
    | `skip` | 没有该下发的决策，或 `ENFORCE_MODE=off` 本来就只判定不下发 |

    `round_lock=None` 时这道闸不生效（离线夹具与未传锁的旧调用）。
    """
    if execute_mode == "off" or not has_enqueue:
        return SKIP_ENFORCE
    # 逐设备轮询没有全局轮次锁，改看**这一台自己的 per-host 锁**有没有续租失败。
    if host_renew_failed:
        return HELD_BY_HOST_LOCK
    if round_lock is not None and round_lock.renew_failed():
        return HELD_BY_ROUND_LOCK
    return DISPATCH_ENFORCE


# ---- 逐设备轮询（2026-11-03，V7 §2.5.2）------------------------------------
#
# 一次只跑一台。除"跨设备 flap 用 2×P 时间窗口"外，其余全部复用整轮路径的
# 同一套组件：`assemble_round`（barrier 只有一个成员，收齐即结算）、
# `fetch_switch`、`apply_side_columns`、`_write_status`、`plan_round`、
# `_dispatch_enforce`。**不另造第二套判定**。

FLAP_KEY = "netpulse:collect:flap:{mac}"


def recent_switch_ids(client, macs, *, window_sec: float, now: float) -> dict[str, set[int]]:
    """每个 MAC 在 `window` 内出现过的交换机集合（含本台，调用方自行剔除）。"""
    if client is None or not macs:
        return {}
    ordered = sorted(macs)
    pipe = client.pipeline()
    for mac in ordered:
        pipe.zrangebyscore(FLAP_KEY.format(mac=mac), now - window_sec, "+inf")
    out = {}
    for mac, rows in zip(ordered, pipe.execute()):
        if rows:
            out[mac] = {int(item) for item in rows}
    return out


def remember_sightings(client, sightings, *, window_sec: float, now: float,
                       terminal_only: bool = True) -> None:
    """把本次看到的 (mac, switch) 记进 2P 窗口。**结算提交之后才写**。

    **只记终端位置**（2026-11-04，任务 2，判据复用 `settlement.terminal_places` 那一份，
    不在这里另写角色白名单——两份判据迟早走散就是 W3-4 的成因）。
    不这么做的代价是实测出来的：窗口里混进干道/上联 sighting 之后，
    「核心机 `Eth-Trunk1` 看到 + 接入机接入口看到」的每一个 MAC 都会在接入机那一次
    被判成 `mac_flap`——**不改位置、不出 `unauthorized`、不投递阻断**，而汇聚机每 150 秒
    续一次窗口、`2P=300` 秒内不会失效，等于**把这些终端永久挡在准入之外**。
    `detection_events` 的 `mac_flap` 近 24 小时 289845 行（占全部事件 73.3%）就是这条的形状。
    整轮时代靠 `settle()` 里「只比较 `places` 的台数」天然不含干道，逐设备化时把这条丢了，
    对照用例 `test_dm.py::test_a_trunk_port_does_not_take_the_location` 只走整轮路径，所以没红。
    """
    if client is None or not sightings:
        return
    items = terminal_places(list(sightings)) if terminal_only else list(sightings)
    if not items:
        return
    pipe = client.pipeline()
    for item in items:
        key = FLAP_KEY.format(mac=item.mac)
        pipe.zadd(key, {str(item.switch_id): now})
        pipe.zremrangebyscore(key, "-inf", now - window_sec)
        pipe.expire(key, int(window_sec) + 60)
    pipe.execute()


log = logging.getLogger(__name__)

#: 取数失败日志的限频窗口（2026-11-25 P1）。
#: **不限频等于没有日志**：一台僵死设备按 P=150 秒空转就是每天 576 条 WARNING，
#: 真出别的事时被刷到看不见；限到 10 分钟，一台一天 144 条，仍然够看清「一直在失败」。
FAIL_LOG_INTERVAL_SEC = 600
FAIL_LOG_PREFIX = "netpulse:log:pollfail:"
#: Redis 不可用时的进程内兜底。**prefork 每子进程各一份，最多放大到子进程数（10）**——
#: 这个放大只在「限频器自己坏了」时出现，比「因为限频器坏了就把日志关掉」可接受：
#: 这一层存在的意义就是可观测性，不能在它失效时反而退回静默。
_fail_log_fallback: dict[str, float] = {}


def _log_fetch_failure(client, switch, terminal: str, info: dict) -> bool:
    """失败打一行 WARNING（同台同 terminal 限频），返回这次是否真打了。

    **为什么会有这个函数**：`except Exception` 把取数异常整体吞进 `skipped`，
    `_public()` 又把 `terminal` 剥掉，于是 Celery 日志里**失败与成功长得一模一样**。
    2026-11-25 那 17 台设备连续十几小时零成功采集，从日志里一个字都看不出来。
    现在失败会留下 `terminal` / `reason` / 异常原文，并与 `collect_failed` 事件同处一地。
    """
    key = f"{FAIL_LOG_PREFIX}{getattr(switch, 'id', '?')}:{terminal}"
    allow: bool | None = None
    if client is not None:
        try:
            # `SET NX EX` 返回 None 表示「窗口内已经有一条」，不是错误。
            allow = bool(client.set(key, 1, nx=True, ex=FAIL_LOG_INTERVAL_SEC))
        except Exception:                              # noqa: BLE001
            allow = None
    if allow is None:
        moment = time.monotonic()
        last = _fail_log_fallback.get(key)
        allow = last is None or moment - last >= FAIL_LOG_INTERVAL_SEC
        if allow:
            _fail_log_fallback[key] = moment
    if allow:
        log.warning("poll_switch #%s %s 取数失败：terminal=%s reason=%s detail=%s",
                    getattr(switch, "id", "?"), getattr(switch, "ip_address", "?"),
                    terminal, info.get("reason") or "-",
                    (info.get("detail") or "-")[:300])
    return allow


def _poll_runtime(runtime: CollectRuntime | None) -> tuple[CollectRuntime, str]:
    """装配 per-host 锁与续租线程（与整轮路径同一套，见 §2.4）。"""
    runtime = runtime or CollectRuntime()
    lock_kind = lock_mode()
    if lock_kind == "memory":
        runtime.lock = MemoryHostLock()
        runtime.renewer = None
        runtime.redis = None
        return runtime, lock_kind
    if runtime.redis is None:
        runtime.redis = redis_client()
    if runtime.redis is not None:
        from netpulse.host_lock import RedisHostLock

        redis_lock = RedisHostLock(runtime.redis, ttl_sec=LOCK_TTL_SEC)
        if isinstance(runtime.lock, MemoryHostLock):
            runtime.lock = DegradableHostLock(redis_lock=redis_lock,
                                             memory_lock=runtime.lock)
        if runtime.renewer is None:
            runtime.renewer = Renewer(redis_lock, interval_sec=RENEW_INTERVAL_SEC)
            runtime.renewer.start()
    return runtime, lock_kind


def _has_unreleased_isolate(session, switch_id: int) -> bool:
    """这台还有没有成功下发且未释放的 isolate 记录。有就绕过 T4 降频每轮采 PVID。"""
    return session.scalars(select(BlockRecord.id).where(
        BlockRecord.switch_id == switch_id,
        BlockRecord.result == "success",
        BlockRecord.released == False,  # noqa: E712
        BlockRecord.action_taken == "isolate_vlan").limit(1)).first() is not None


def poll_switch(job, *, session, schedule, keys=None, walk_fn=None, column_fn=None,
                cli_text_fn=None, source=None, now=None, gate_fn=None,
                icmp_channel=None, on_progress=None, channel_for=None,
                runtime: CollectRuntime | None = None, policies=None,
                side_walk=None, dedupe_claims: list[str] | None = None,
                probe: bool = False) -> dict:
    """一次设备轮询：取数 → 结算 → 落库 → 状态 → 事件 → 阻断决策 → 记录。

    与整轮的区别只有三处：① 只有一台，barrier 一个成员；② 跨设备 flap 看 2P
    窗口（`recent_switch_ids` / `remember_sightings`）；③ 调度单位是本台。

    `dedupe_claims`（2026-11-04，任务 3）：**由调用方持有的一个列表**，本函数把本次
    新占的去重键追加进去。做成入参而不是返回值，是因为 `LedgerRace` 会从函数中间抛出去——
    返回值那条路走不到调用方，**键占了、行没落库**就成了「这一小时的告警永久丢失」。
    调用方（`celery_app.poll_switch_task`）在任何回滚路径上都要 `event_dedupe.release()`。

    `probe=True`（2026-11-19 P4，trap 触发）：取数、结算、台账、事件与阻断判定照常；
    **不写状态/可用性样本、不跑旁路列与负载列、不更新 `last_collect_time` / `poll_seq`**。
    失败（不可达/取数异常）照旧不结算，因此也不推进 `miss_rounds`。
    """
    from netpulse import enforce_service
    from netpulse.binding_rules import binding_violation_events
    from netpulse.collect_health import collect_failed_events, stale_collect_events
    from netpulse.collect_round import terminal_of
    from netpulse.collect_store import (
        effective_authorized_macs,
        ledger_rows_locked,
        load_port_bindings,
        load_ports,
        persist_decision_events,
        persist_switch,
    )
    from netpulse.policies import enabled_policies
    from netpulse.services import _probe_credentials, latest_config_block_names
    from netpulse.settlement import LedgerRow, settle_switch
    from netpulse.stores import configured_period

    moment = now or datetime.now(timezone.utc)
    poll_started = time.monotonic()
    # ---- 阶段计时（2026-11-04，容量整改第 0 步）--------------------------
    # **这不是调试用代码，是容量判据的一部分**：`task_seconds` 只给总数，
    # 2026-11-04 实测中位 101 秒、而 19 列 SNMP 走表只要 31 秒，剩下的钱花在哪
    # 靠猜是猜不出来的（猜过两轮：DB 往返、连接池，都不是）。
    # 每一段都是 `time.monotonic()` 差值，无 I/O、无分配；一条轮询只多几微秒。
    # 落库走 `record_poll` 的 `phases`，读取用「按 switch_id 取最近 N 条」。
    # **段名不要改**：看板与容量脚本按这些键聚合，改名等于历史断档。
    phases: dict[str, float] = {}
    _mark_at = [poll_started]

    def _mark(name: str) -> None:
        now_mono = time.monotonic()
        phases[name] = round(now_mono - _mark_at[0], 3)
        _mark_at[0] = now_mono

    runtime, lock_kind = _poll_runtime(runtime)
    source = source or MacSource()
    switch = session.get(Switch, job.switch_id)
    if (switch is None or not switch.is_active or switch.vendor != "huawei"
            or getattr(switch, "collect_paused", False)):
        # 停采/下架/非华为：删掉 due 后**必须 abort 释放 inflight**（§30.28 B2）。
        # 原来只 `remove()` 不 `abort()`，inflight 条目要等租约（≥300 秒）过期才被
        # reap，期间 `room` 少一个槽、`overdue_not_dispatched` 判据被掩盖。
        # `abort` 用 Lua 比对 token、重复调用幂等（与 `_on_final` 同款）。
        schedule.remove(job.switch_id)
        schedule.abort(job)
        return {"dispatched": False, "reason": "not_eligible",
                "switch_id": job.switch_id, "reschedule": False}

    period_sec = configured_period()
    fixture_mode = walk_fn is not None and keys is None
    # **没有可用 SNMP 凭证**：配置错，不是设备故障（§26.3）。写一行
    # `state='unconfigured'`，不取数、不推进 miss_rounds，照常排下一次。
    if keys is not None and not fixture_mode:
        gap = status_probe.snmp_credential_gap(switch)
        if gap:
            status_report = ({"skipped": ["probe"]} if probe else _write_status(
                session, samples={}, terminals={}, skipped={},
                unconfigured=[(switch, gap)], now=moment, period_sec=period_sec,
                round_no=int(switch.poll_seq or 0), enabled=True,
                load_by_switch={}))
            return {"dispatched": True, "reason": "unconfigured",
                    "switch_id": switch.id, "terminal": "unconfigured",
                    "poll_seq": int(switch.poll_seq or 0), "status": status_report,
                    "events": 0, "settle": None,
                    "task_seconds": round(time.monotonic() - poll_started, 3)}
    views = load_ports(session, [switch.id])
    port_states = [PortState(
        switch_id=view.switch_id, port_ifindex=view.port_ifindex, role=view.role,
        port_name=view.port_name, mac_count_threshold=view.mac_count_threshold,
        suspect_cascade=view.suspect_cascade,
        enforce_suppressed=view.enforce_suppressed,
        link_type=view.link_type, allowed_vlans=view.allowed_vlans,
        # B3-3：`load_block_effect` 的 `shutdown` 判据要读这两列（§5.2 第 5 条）。
        admin_status=view.admin_status, access_vlan=view.access_vlan,
        pvid=view.pvid, pvid_observed_at=view.pvid_observed_at,
    ) for view in views]
    gate_reports: dict[int, status_probe.GateResult] = {}

    def _on_gate(switch_id: int, result) -> None:
        gate_reports[switch_id] = result

    if fixture_mode:
        icmp = icmp_probe.Channel(False, "fixture")
        effective_gate = gate_fn
        credentials = {"ip_address": switch.ip_address,
                       "snmp_version": switch.snmp_version or "v2c",
                       "community": "fixture"}
    else:
        icmp = icmp_channel or icmp_probe.channel([switch.ip_address])
        effective_gate = gate_fn or status_probe.gate
        credentials = _probe_credentials(keys, switch)

    if on_progress is not None:
        on_progress({"switch_id": switch.id, "phase": "mac"})
    _mark("pre")            # 建运行时 / 读端口 / 解凭证 / 门控前置
    started = time.monotonic()
    sightings: list = []
    terminal = "success"
    skipped: dict = {}
    try:
        text = cli_text_for(switch, cli_text_fn=cli_text_fn, walk_fn=walk_fn,
                            column_fn=column_fn, keys=keys)
        sightings = fetch_switch(
            switch, source=source, credentials=credentials, walk_fn=walk_fn,
            port_views=views, lock=runtime.lock, timeout_sec=runtime.timeout_sec,
            cli_text=text, renewer=runtime.renewer,
            gate_fn=effective_gate, icmp=icmp,
            on_gate=None if fixture_mode else _on_gate,
        )
    except FetchNotReady as exc:
        terminal = "drop"
        skipped = {switch.id: {"terminal": "drop", "reason": "not_ready",
                               "detail": str(exc)[:300]}}
    except Exception as exc:                            # noqa: BLE001
        terminal = terminal_of(exc)
        skipped = {switch.id: {"terminal": terminal,
                               "reason": getattr(exc, "reason", None) or type(exc).__name__,
                               "detail": str(exc)[:300]}}
    mac_seconds = round(time.monotonic() - started, 3)
    _mark("fetch")          # MAC 段：SNMP 走表 + ICMP 门控（含 per-host 锁）
    if terminal != "success":
        # 失败必须留痕（2026-11-25 P1）：这里以前一条日志都没有。
        # 探测（`probe=True`）也打——它失败同样意味着「这条 trap 的现场没取到」。
        _log_fetch_failure(runtime.redis, switch, terminal,
                           skipped.get(switch.id) or {})
    if on_progress is not None:
        on_progress({"switch_id": switch.id, "phase": "mac_done"})

    # ---- 取数失败不结算（2026-11-05 B1-1，S-02）----------------------------
    # 原来下面整段无论 terminal 是什么都跑：异常被吞 → sightings=[] → barrier 记
    # success → settle_switch 对本台**全部**台账行 miss_rounds+1 → 设备不可达时
    # 连续几轮就把在线终端写成 offline。现有「失败不推进」用例走的是
    # run_round(fetch=raising) 整轮路径，测不到逐设备的 poll_switch，所以一直全绿。
    # 现在只有 terminal == "success" 才结算 / 落库 / 记 flap 窗口 / 产 plan；
    # 失败时状态行、过期事件、task_runs、阶段计时**照常写**，台账一动不动。
    settled = None
    report = None
    outcome = None
    plan = None
    events: list[dict] = []
    enforce_result = None
    isolate_result = None
    deduped_settle = 0
    deduped_decisions = 0
    terminal_only = False
    dedupe_on = False
    from netpulse import event_dedupe, runtime_flags

    if terminal == "success":
        if policies is None:
            policies = enabled_policies(session)
        authorized = effective_authorized_macs(session, now=moment)
        # ---- 写放大三项改造的灰度位（2026-11-04，见 netpulse/runtime_flags.py）----
        terminal_only = runtime_flags.enabled_for(runtime_flags.TERMINAL_ONLY, switch.id)
        dedupe_on = runtime_flags.enabled_for(runtime_flags.EVENT_DEDUPE, switch.id)
        if dedupe_claims is None:
            dedupe_claims = []
        # 任务 1：**预读的锁集合只取本台有终端位置的 MAC**。
        # `ledger_rows_locked` 的另一支（`current_switch_id == 本台`）不动，所以
        # 「原本定位在本台、这一轮只在干道/上联被看到」的行仍然会被读进来并复位
        # `miss_rounds`（P0-1）。实测非终端口承载 96.6% 的 MAC 数（终端 700 / 非终端 20160），
        # 这一支不收，`FOR UPDATE` 的行数就还是 275~446。
        # **与 `persist_switch` 里那一处必须同判据**：不同步就是「一处锁 300 行、一处锁 30 行」。
        own_sightings = [item for item in sightings if item.switch_id == switch.id]
        terminal_macs = {item.mac for item in terminal_places(own_sightings)}
        locked = ledger_rows_locked(session, switch.id, terminal_macs if terminal_only
                                    else {item.mac for item in sightings})
        rows = [LedgerRow(mac=row.mac_address, miss_rounds=row.miss_rounds or 0,
                          status=row.status or "online",
                          current_switch_id=row.current_switch_id,
                          current_port_ifindex=row.current_port_ifindex,
                          current_port_name=row.current_port_name)
                for row in locked.values()]
        window = max(1.0, 2.0 * float(period_sec))
        wall_now = time.time()
        # 读窗口的 MAC 集合 = 终端 sighting ∪ 本台现有行。**少了后半截会退化成假离线**：
        # 缺席结算靠 `recent.get(mac)` 判断「只是刚搬走」，读不到就会把在线终端推进 `miss_rounds`。
        read_macs = set(terminal_macs) | {row.mac for row in rows}
        recent = (recent_switch_ids(runtime.redis, read_macs, window_sec=window, now=wall_now)
                  if runtime.redis is not None else {})

        def _settle_one(**kw):
            return settle_switch(
                kw["rows"], kw["sightings"], switch.id,
                period_sec=kw["period_sec"], whitelisted=kw["whitelisted"],
                ports=kw["ports"], recent_switch_ids=recent, terminal_only=terminal_only)

        open_blocks = {key: value for key, value in
                       enforce_service.load_open_blocks(session).items()
                       if key[0] == switch.id}
        port_index = {(port.switch_id, port.port_ifindex): port for port in port_states}
        from netpulse.collect_health import interval_state as _interval_state

        interval_sec = _interval_state(period_sec, session=session).get("interval_sec")
        block_effect = enforce_service.load_block_effect(
            open_blocks, port_index, now=moment,
            period_sec=period_sec, interval_sec=interval_sec)
        drift_announced = enforce_service.drift_announced(session, open_blocks)
        effect_unknown = enforce_service.effect_unknown_announced(session, open_blocks)
        # 已离开隔离目标的端口从「豁免 trap 抑制」集合里移除（P4）。
        # 只认 `False`（PVID 新鲜且不等于目标）；`None` 不动——不知道就不改状态。
        if runtime.redis is not None and open_blocks:
            from netpulse import trap_probe

            for _key, _record in open_blocks.items():
                if (getattr(_record, "action_taken", None) == "isolate_vlan"
                        and block_effect.get(_key) is False):
                    trap_probe.clear_isolated(runtime.redis, *_key)
        execute_mode = enforce_service.mode()
        firmware = {switch.id: switch.firmware_version}
        config_names = latest_config_block_names(session, firmware)

        # ---- 阶段 2：隔离口看护（P5）-----------------------------------------
        # **求值放在结算之后**（`assemble_round` 的 `isolate_fn` 回调里），
        # 这样 `cascade` 与 `mac_flap` 用的是**本轮**结果；本函数只提供回调和
        # `session`，`assemble_round` 自己仍然不碰库。
        # **只读求值，不推进计数**：本轮落库成功（`report['applied']`）才提交扫描位，
        # 幂等栅栏不过的那一次既不算一次扫描，也不执行任何设备动作。
        # trap 探测（`probe=True`）不算一次扫描——它不是周期轮。
        def _isolate(settled_outcome, keyed_ports):
            from netpulse import isolate_watch

            cascade = settled_outcome.settled.cascade or {}
            ports_now = {
                key: replace(state,
                             suspect_cascade=bool(cascade.get(key, state.suspect_cascade)))
                for key, state in keyed_ports.items()
            }
            flapped = {event.get("mac")
                       for event in (settled_outcome.settled.events or ())
                       if event.get("event_type") == "mac_flap"}
            return isolate_watch.collect_decisions(
                session, switch, sightings=settled_outcome.sightings,
                authorized=authorized, open_blocks=open_blocks,
                ports=ports_now, token=job.token, now=moment,
                flapped=flapped)

        # **探测轮不求值，但要让普通策略避开 `manual_wait` 的口**：否则人工
        # `undo shutdown` 之后的一次 trap 探测就会把它再关回去。
        probe_held = None
        if probe:
            from netpulse import isolate_watch

            probe_held = isolate_watch.manual_wait_ports(session, switch.id)

        assembled = assemble_round(
            [switch], ports=port_states, ledger=rows, authorized=authorized,
            fetch=lambda _switch: sightings, runtime=runtime, now=moment,
            period_sec=period_sec, policies=policies, firmware_by_switch=firmware,
            workers=1, open_blocks=open_blocks, block_effect=block_effect,
            drift_announced=drift_announced, config_names=config_names,
            effect_unknown_announced=effect_unknown,
            settle_fn=_settle_one,
            isolate_fn=None if probe else _isolate,
            held_ports=probe_held,
        )
        outcome = assembled.get("outcome")
        settled = outcome.settled if outcome is not None else None
        plan = assembled.get("plan")
        isolate_decisions = assembled.get("isolate_decisions") or []

        def _settle_event_filter(events_list):
            """任务 3：`unauthorized` 按小时去重。

            **这个回调只在 `persist_switch` 判过幂等栅栏之后被调用**（位置不是随手放的：
            栅栏不过的那一次如果占了键，这一小时就再也没有这条告警了）。
            """
            nonlocal deduped_settle
            if not dedupe_on or runtime.redis is None:
                return events_list, 0
            kept, dropped = event_dedupe.filter_events(
                runtime.redis, switch.id, events_list,
                source=event_dedupe.SOURCE_SETTLE, claims=dedupe_claims)
            deduped_settle += dropped
            return kept, dropped

        _mark("settle")         # 台账行预读（FOR UPDATE）+ 跨台 flap 窗口 + 结算
        if settled is not None and outcome is not None:
            report = persist_switch(
                session, switch.id, settled,
                sightings=outcome.sightings, terminal=terminal,
                token=job.token, now=moment, port_views=port_states,
                authorized=authorized,
                event_filter=_settle_event_filter if dedupe_on else None,
                probe=probe)
            if report.get("applied"):
                # B3-4：**这里只登记、不写 Redis**。真正写窗口放在
                # `celery_app.poll_switch_task` 的 `session.commit()` 之后——
                # 台账与 flap 窗口必须同生死，回滚时不许留下「行没了、窗口还在」。
                # 任务 2 的「只记终端位置」判据仍在 `remember_sightings` 里，
                # 用同一份 `terminal_only`，不在这里另写。
                runtime.pending_sightings = list(outcome.sightings)
                runtime.flap_window_sec = window
                runtime.flap_now = wall_now
                runtime.flap_terminal_only = terminal_only
    _mark("persist")        # 台账 / 事件 / 历史 / 端口计数的单事务落库

    # ---- 旁路列（档位按本台 poll_seq）--------------------------------------
    side: dict = {}
    side_seconds = None
    labels = [] if probe else tiers_for_switch(
        switch.id, int(switch.poll_seq or 0), switch.side_tiers_done,
        force_t4=_has_unreleased_isolate(session, switch.id))
    columns = columns_for_tiers(labels) if labels else None
    walker = side_column_walker(column_fn=column_fn, walk_fn=walk_fn, keys=keys,
                                side_walk=side_walk,
                                columns_for=lambda _switch: columns)
    if walker is not None and terminal == "success" and not probe:
        def _side_credentials(_switch):
            if column_fn is not None:
                return None
            if fixture_mode:
                return credentials
            return _probe_credentials(keys, _switch)

        began = time.monotonic()
        walked = collect_side_blobs(
            [switch], walker=walker, credentials_for=_side_credentials,
            timeout_sec=runtime.timeout_sec, workers=1, on_progress=on_progress,
            lock=runtime.lock, renewer=runtime.renewer)
        for switch_id, blob, error, seconds in walked:
            if error is not None:
                side_report = {"skipped": ["side_walk"], "error": error}
            else:
                try:
                    side_report = apply_side_columns(session, switch_id, blob, now=moment)
                except Exception as exc:                # noqa: BLE001
                    side_report = {"skipped": ["side_walk"],
                                   "error": f"{type(exc).__name__}: {exc}"}
            side[switch_id] = {
                "if_rows": side_report.get("if_rows", 0),
                "svi_rows": side_report.get("svi_rows", 0),
                "arp_filled": side_report.get("arp_filled", 0),
                "lldp_rows": side_report.get("lldp_rows", 0),
                "serial": side_report.get("serial"),
                "skipped": list(side_report.get("skipped") or []),
                "seconds": round(seconds, 3),
            }
            side_seconds = round(time.monotonic() - began, 3)
        if labels:
            merged = mark_tiers_done(switch.side_tiers_done, labels)
            if merged != (switch.side_tiers_done or ""):
                switch.side_tiers_done = merged
    _mark("side")           # 旁路列走表 + `apply_side_columns` 的落库

    # ---- 负载两列（按本台 poll_seq 每 N 次一读）--------------------------
    load_by_switch: dict[int, dict] = {}
    if (not probe and status_probe.load_poll_enabled() and not fixture_mode
            and terminal == "success"
            and int(switch.poll_seq or 0) % max(1, status_probe.load_every_rounds()) == 0):
        try:
            load_by_switch[switch.id] = status_probe.read_load(credentials, walk_fn=walk_fn)
        except Exception as exc:                        # noqa: BLE001
            load_by_switch[switch.id] = {"enabled": True, "cpu": None, "mem": None,
                                         "entity": None,
                                         "reason": f"{type(exc).__name__}: {exc}"}

    status_report = ({"skipped": ["probe"]} if probe else _write_status(
        session, samples=gate_reports, terminals={switch.id: terminal},
        skipped=skipped, unconfigured=[], now=moment, period_sec=period_sec,
        round_no=int(switch.poll_seq or 0), enabled=not fixture_mode,
        load_by_switch=load_by_switch))
    _mark("status")         # 状态行写入（含每 N 次一轮的负载两列）

    extra: list[dict] = ([] if probe else
                         stale_collect_events(session, [switch.id], moment,
                                              period_sec=period_sec))
    if not probe and terminal != "success":
        # 「这一轮就是失败、原因是 X」（2026-11-25 P1）。与 `collect_stale`
        # （「很久没成功」）互补：stale 要等阈值，这条第一次失败就可见。
        # `unconfigured` 在取数之前就早返回了，走不到这里；函数里仍留了防御判断。
        failure = skipped.get(switch.id) or {}
        extra.extend(collect_failed_events(
            session, switch.id, terminal=terminal,
            reason=failure.get("reason"), detail=failure.get("detail"),
            now=moment))
    if settled is not None:
        extra.extend(binding_violation_events(
            outcome.sightings, load_port_bindings(session, now=moment),
            success_ids={switch.id}))
    # plan / events / enforce_result / deduped_decisions 都在结算段初始化（B1-1）；
    # 取数失败时保持 None / 空，下面只写「过期事件」，台账不增不减。
    if plan is not None:
        events = decision_events(plan, hold_enqueue=(execute_mode == "off"))
        # 任务 3 的另一半（P0-3）：决策侧那一行也要去重，否则每个未授权 MAC 每轮还是两行。
        # **去重只作用于「写告警行」，不作用于「判定」**——`plan` 是拿**全量** settled.events
        # 算出来的（上面那行），所以阻断投递的时机、单台配额、护栏复核一概不受去重影响。
        # 顺序判据：只有 `persist_switch` 真的落库了（`applied`）才占键；栅栏不过的那一次
        # 连 settle 侧都没写，这里也不许占键。
        if (dedupe_on and runtime.redis is not None and events
                and report is not None and report.get("applied")):
            events, deduped_decisions = event_dedupe.filter_events(
                runtime.redis, switch.id, events,
                source=event_dedupe.SOURCE_DECISION, claims=dedupe_claims)
        drift = enforce_service.drift_events(plan, open_blocks=open_blocks)
        # P3（2026-11-24 告警噪声治理）：**只有周期采集主路径**打开这个开关。
        # 台账已定位在别台的 MAC，在别的台上联口被看到是二层正常传播，
        # 那条无位置告警不提供可处置信息（实测可去 27.7% 的无位置行）。
        # 其余 3 处调用点用默认关——它们产出的类型不同，无条件过滤会隐式牵动全部。
        persist_decision_events(session, list(events) + extra + drift, now=moment,
                                suppress_located_unplaced=True)
        # 阶段 2 的动作要在普通阻断之前执行：`plan` 已经把这些端口记成
        # `held_by_isolate_watch` 跳过，剩下没被占用的端口才走 `_dispatch_enforce`。
        if (not probe and isolate_decisions and report is not None
                and report.get("applied")):
            from netpulse import isolate_watch

            isolate_watch.commit_scans(
                isolate_decisions, token=job.token, now=moment)
            isolate_result = isolate_watch.execute_decisions(
                session, switch, isolate_decisions, keys=keys, now=moment,
                mode=execute_mode, lock=runtime.lock, renewer=runtime.renewer,
                channel_factory=channel_for)
        decision = enforce_dispatch_decision(
            execute_mode=execute_mode, has_enqueue=bool(plan.enqueue),
            host_renew_failed=bool(getattr(runtime.lock, "renew_failed", None)
                                   and runtime.lock.renew_failed(switch.id)
                                   if hasattr(runtime.lock, "renew_failed") else False))
        if decision == HELD_BY_HOST_LOCK:
            enforce_result = {"held": True, "reason": "lock_renew_failed"}
        elif decision == DISPATCH_ENFORCE:
            enforce_result = _dispatch_enforce(
                session, plan, targets=[switch], policies=policies,
                firmware=firmware, open_blocks=open_blocks, keys=keys,
                now=moment, mode=execute_mode, channel_for=channel_for,
                lock=runtime.lock, renewer=runtime.renewer,
                trigger=("trap_probe" if probe else "periodic"),
                request_id=job.token)
    else:
        persist_decision_events(session, extra, now=moment)

    _mark("events")         # 过期事件 / 绑定违规 / 决策事件 / 阻断判定
    report_summary = {
        "dispatched": True,
        "reason": "dispatched",
        "switch_id": switch.id,
        # **整次任务的墙钟**（MAC + 旁路列 + 结算 + 落库）。`mac_seconds` 只是
        # MAC 段，2026-11-03 上线后发现它被当成"单台耗时"读，低估了 5~10 倍。
        "task_seconds": round(time.monotonic() - poll_started, 3),
        "terminal": terminal,
        # **失败现场必须出得来**（2026-11-25 P1）：`skipped` 一直只在函数内部
        # 传给 `_write_status`，`report_summary` 里没有它，于是 `task_runs`
        # 只能记下「失败了」、记不下「为什么」。形状是
        # `{switch_id: {terminal, reason, detail}}`，`detail` 在源头已截 300 字符。
        "skipped": skipped,
        "poll_seq": int(switch.poll_seq or 0),
        # 阶段拆分（2026-11-04）。键名固定，见函数开头的说明。
        "phase_sec": dict(phases),
        "mac_seconds": mac_seconds,
        "side_seconds": side_seconds,
        "side": side,
        "side_tiers": list(labels),
        "status": status_report,
        "settle": report,
        "events": len(events) + len(extra),
        "enforce": enforce_result,
        "isolate": isolate_result,
        "lock_mode": lock_kind,
        "lock_degraded": bool(getattr(runtime.lock, "degraded", False)),
        # 灰度位**必须回写到读数里**：「台账行少了」这件事在没有开关读数的情况下
        # 与「判定坏了」在库里长得一模一样（AGENTS：回落必须可见的同一条纪律）。
        # `terminal_only` / `event_dedupe` 是名单原文（`all` / `off` / `320,406`），
        # 不是布尔——「只对两台生效」和「关了」要分得开。
        "write_amp": {
            "terminal_only": runtime_flags.describe(runtime_flags.TERMINAL_ONLY),
            "event_dedupe": runtime_flags.describe(runtime_flags.EVENT_DEDUPE),
            "applied_here": {"terminal_only": terminal_only,
                             "event_dedupe": dedupe_on},
            "deduped_settle": deduped_settle,
            "deduped_decisions": deduped_decisions,
        },
    }
    return report_summary
