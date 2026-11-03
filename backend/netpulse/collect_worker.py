"""把一轮采集收口。默认不从 `tick` 进来：周期采集开关关着时根本不会调用这里。

barrier 在同一次调用里收齐。拆成每台一个 Celery 任务要有结果后端才能等齐再结算；
当前只有 broker，没有 result backend。半轮先结算会把没回来的设备写成失败。
所以本波不按 IP 分队列，也不在 tick 里把每台 `delay` 出去。

熔断计数和 per-host 锁在这次进程里。库表没有失败计数字段，不为此改表。
多进程各自计数，重启即清零。这是本波的边界，不是全网熔断的最终形态。
"""

from __future__ import annotations

import json
import os
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field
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
    parse_entity_serial,
    parse_if_table,
    parse_lldp,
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
    DetectionEvent,
    DeviceLedger,
    LldpNeighbor,
    Switch,
    SwitchPort,
    SwitchSvi,
)
from netpulse.settlement import PortState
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


def tiers_for_switch(switch_id: int, round_no: int, done: str | None) -> tuple[str, ...]:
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
        detail = decision.detail or decision.reason
        event_type = decision.reason
        if decision.kind == KIND_ENQUEUE:
            if not hold_enqueue:
                continue
            event_type = "enforce_held"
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
        "if_rows": 0, "svi_rows": 0, "arp_conflicts": 0, "arp_filled": 0,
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
    for row in interfaces:
        if port_kind(row["port_name"]) not in ("port", "aggregate"):
            continue
        port = session.scalars(
            select(SwitchPort).where(
                SwitchPort.switch_id == switch_id,
                SwitchPort.port_ifindex == row["port_ifindex"],
            )
        ).one_or_none()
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


def _fill_arp_ips(session, switch_id: int, rows: list[dict], conflicts: list[dict], now) -> int:
    """同一 MAC 在这张 ARP 里只有一个 IP 才回填。冲突 IP 不选边。"""
    if session is None:
        return 0
    blocked = {item["ip"] for item in conflicts}
    by_mac: dict[str, set[str]] = {}
    for row in rows:
        if row["ip"] in blocked:
            continue
        by_mac.setdefault(row["mac"], set()).add(row["ip"])
    filled = 0
    for mac, ips in by_mac.items():
        if len(ips) != 1:
            continue
        ip = next(iter(ips))
        ledger = session.scalars(
            select(DeviceLedger).where(DeviceLedger.mac_address == mac)
        ).one_or_none()
        if ledger is None:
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


def _replace_lldp(session, switch_id: int, neighbors: list[dict], now) -> int:
    if session is None:
        return len(neighbors)
    existing = list(session.scalars(select(LldpNeighbor).where(LldpNeighbor.switch_id == switch_id)))
    for row in existing:
        session.delete(row)
    # 先落删除，再插新行。否则旧行还在，唯一约束会把这一台整表替换打成失败。
    if existing:
        session.flush()
    kept = 0
    seen = set()
    for item in neighbors:
        chassis = item["remote_chassis_id"] or ""
        key = (item["local_port_ifindex"], chassis)
        if key in seen:
            continue
        seen.add(key)
        session.add(LldpNeighbor(
            switch_id=switch_id,
            local_port_ifindex=item["local_port_ifindex"],
            remote_sys_name=item["remote_sys_name"] or None,
            remote_chassis_id=item["remote_chassis_id"] or None,
            remote_port_desc=item["remote_port_desc"] or None,
            remote_port_id=item.get("remote_port_id") or None,
            matched_switch_id=_match_neighbor(session, switch_id, item.get("remote_sys_name")),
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
                   config_names=None, order=None):
    """不碰数据库的一轮。`fetch(switch)` 抛 `FetchNotReady` / `CollectionFailed`。

    `workers` 是**同时取数的设备数**（§2.5 的 `W`）。默认 1 = 原来的串行语义，
    离线单测不因为并发变得不确定。
    `config_names` —— `{switch_id: 配置原文的接口块名集合}`，由有 session 的调用方从
    `config_backups` 取（`services.latest_config_block_names`）。**本函数不碰库**，所以只透传。
    它决定判定层要不要校验「端口名进不进得了接口视图」（§5.1 端口名自检）。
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
    )
    # 连续失败计数**只是指标**：不参与投递，也没有「到几次就不试」的阈值（§10.1）。
    for switch_id, kind in outcome.terminals.items():
        runtime.fail_counts[switch_id] = _next_fail_count(
            runtime.fail_counts.get(switch_id, 0), kind)
    plan = EnforcePlan()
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
            )
            keyed[(port.switch_id, port.port_ifindex)] = state
        plan = plan_round(
            outcome.settled.events,
            ports=keyed,
            policies=policies,
            open_blocks=open_blocks or {},
            block_effect=block_effect or {},
            drift_announced=drift_announced or (),
            admission_exempt={
                switch.id for switch in targets if getattr(switch, "admission_exempt", False)
            },
            config_names=config_names,
        )
    return {
        "dispatched": True,
        "reason": "dispatched",
        "round_id": round_id,
        "outcome": outcome,
        "plan": plan,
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
                      keys, now, mode: str, channel_for=None, lock=None, renewer=None) -> dict:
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
SKIP_ENFORCE = "skip"


def enforce_dispatch_decision(*, execute_mode: str, has_enqueue: bool,
                              round_lock=None) -> str:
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
    if round_lock is not None and round_lock.renew_failed():
        return HELD_BY_ROUND_LOCK
    return DISPATCH_ENFORCE


def run_collect_round(session, *, now: datetime | None = None, keys=None, walk_fn=None,
                      column_fn=None, cli_text_fn=None, runtime: CollectRuntime | None = None,
                      source: MacSource | None = None, policies=None, side_walk=None,
                      on_progress=None, round_id: str | None = None,
                      workers: int | None = None, channel_for=None,
                      gate_fn=None, icmp_channel=None, round_lock=None) -> dict:
    """从库里取出目标，跑完一轮，成功的才落库。

    `round_lock` 是**这一轮拿着的那把全局轮次锁**（`host_lock.RoundLock`）。
    采集是**单入口**（2026-11-03 起）：只有 `collect_shell.tick()` 会传进来
    （beat 看门狗 → 锚定排程；前端按钮已降级为催采标志，不再并行跑轮）。
    本轮结束前要查它的 `renew_failed()`——**续租失败就不投递 `enforce`**
    （§2.4 第 4 条在轮次层面的落点）。缺省 `None` 时这道闸不生效，
    与 2026-10-30「beat 侧漏传锁」是同一类静默失效，所以由
    `RoundLockWiringTests` 钉住。

    **并发的边界**：只有 `fetch`（取数）进工人池；`load_inputs` 与 `persist_round`
    都在主线程、用同一个 `Session`。所以池子里的闭包**一个查询都不发**——
    设备对象在 `collect_targets` 里已经取好，凭证只是解密，不碰库。
    以后往 `fetch` 里加任何 `session.xxx` 都会变成跨线程用 Session，那是数据损坏级错误。

    `policies=None` 表示**从库里读已启用的策略**；显式传 `()` 是「本轮没有策略」，
    给离线判据用。两者的区别必须保留：把 `()` 当成「没传」会让测试读到开发库的策略。
    """
    moment = now or datetime.now(timezone.utc)
    runtime = runtime or CollectRuntime()
    source = source or MacSource()
    if workers is None:
        from netpulse.stores import configured_workers

        workers = configured_workers()
    workers = max(1, int(workers))
    from netpulse import enforce_service
    from netpulse.policies import enabled_policies

    # **装配跨进程锁与续租任务**（W2-2，§2.4）。
    #
    # Redis 不可用时**不静默**：锁降级成进程内的（读侧可接受），
    # 而 `DegradableHostLock.degraded` 会被记进本轮结果，运维看得见。
    # **写侧（阻断下发）不降级**——没有跨进程锁就不能下发。
    #
    # `NETPULSE_HOST_LOCK=memory` 是**退路**：只用进程内锁，**只在单副本部署下安全**。
    # 它存在的理由是 Redis 出问题时还能继续跑（2026-10-22 实测到开发机的 Redis 时钟
    # 跳变会让锁键成片过期，一轮丢 19/77 台）。**没有 `off`**——没有锁就是
    # 「两台设备同时被写」的可能。
    lock_kind = lock_mode()
    if lock_kind == "memory":
        runtime.lock = MemoryHostLock()
        runtime.renewer = None
        runtime.redis = None
    else:
        if runtime.redis is None:
            runtime.redis = redis_client()
        redis_lock = None
        if runtime.redis is not None:
            from netpulse.host_lock import RedisHostLock

            redis_lock = RedisHostLock(runtime.redis, ttl_sec=LOCK_TTL_SEC)
        if isinstance(runtime.lock, MemoryHostLock) and redis_lock is not None:
            runtime.lock = DegradableHostLock(redis_lock=redis_lock,
                                             memory_lock=runtime.lock)
        if runtime.renewer is None and redis_lock is not None:
            runtime.renewer = Renewer(redis_lock, interval_sec=RENEW_INTERVAL_SEC)
            runtime.renewer.start()

    if policies is None:
        policies = enabled_policies(session)
    targets = collect_targets(session)
    from netpulse.stores import configured_period

    period_sec = configured_period()
    # **没有可用 SNMP 凭证的设备不进本轮**（§26.3、§10.1 的分母口径）：
    # 那是配置错，不是设备故障。它们也不产生历史样本，只写一行
    # `state='unconfigured'`，好让看板说清「这一台是没配好，不是不在线」。
    # 判据读的是采集真正会用的那份解析快照，不查档案表。
    unconfigured: list[tuple[Switch, str]] = []
    if keys is not None:
        ready = []
        for switch in targets:
            gap = status_probe.snmp_credential_gap(switch)
            if gap:
                unconfigured.append((switch, gap))
            else:
                ready.append(switch)
        targets = ready
    switch_ids = [switch.id for switch in targets]
    # **投递顺序改 LPT（D19）**：慢台先派，压掉负载不均造成的尾部空转。
    # 只影响入池顺序与旁路列的派发顺序，不影响结算（归并仍按 switch_id）。
    order = dispatch_order(session, switch_ids)
    dispatch_rank = {switch_id: index for index, switch_id in enumerate(order)}
    loaded = load_inputs(session, switch_ids, now=moment)
    # 阻断上下文：**在取数之前读**，所以 `block_effect` 用的是上一轮旁路列的结果。
    # 差一轮是刻意的保守方向：看不到就按「仍在阻断」，最多多等一轮，
    # 而反过来会在每轮重复下发同一条命令（见 enforce_service.load_block_effect）。
    open_blocks = enforce_service.load_open_blocks(session)
    port_index = {(port.switch_id, port.port_ifindex): port for port in loaded.ports}
    block_effect = enforce_service.load_block_effect(open_blocks, port_index)
    drift_announced = enforce_service.drift_announced(session, open_blocks)
    execute_mode = enforce_service.mode()
    mac_seconds: dict[int, float] = {}
    side_seconds: dict[int, float] = {}
    from netpulse.services import _probe_credentials, latest_config_block_names

    # **离线回放模式**（注入了 `walk_fn` 且没有主密钥）：既不发包也不写看板。
    # 拿夹具 IP 去 ping / GET 只会得到「不可达」，那是探针的错，不是设备的。
    fixture_mode = walk_fn is not None and keys is None
    if fixture_mode:
        icmp = icmp_probe.Channel(False, "fixture")
        effective_gate = gate_fn
    else:
        # 第 4 项自检要「对一台在册交换机 ping 通」。样本优先取**最近采到过**的设备：
        # 拿一台长期关机的当样本，会把「设备关机」误判成「本机 ICMP 被禁」。
        sample_ips = [switch.ip_address for switch in targets
                      if switch.last_collect_time is not None][:3]
        icmp = icmp_channel or icmp_probe.channel(sample_ips)
        effective_gate = gate_fn or status_probe.gate

    gate_reports: dict[int, status_probe.GateResult] = {}

    def _collect_gate(switch_id: int, result) -> None:
        gate_reports[switch_id] = result

    def fetch(switch):
        started = time.monotonic()
        if on_progress is not None:
            on_progress({"switch_id": switch.id, "phase": "mac"})
        try:
            # **只对 `mac_source='cli'` 的设备开 SSH**，规则见 `cli_text_for`。
            text = cli_text_for(switch, cli_text_fn=cli_text_fn, walk_fn=walk_fn,
                                column_fn=column_fn, keys=keys)
            if fixture_mode:
                credentials = {
                    "ip_address": switch.ip_address,
                    "snmp_version": switch.snmp_version or "v2c",
                    "community": "fixture",
                }
            else:
                credentials = _probe_credentials(keys, switch)
            return fetch_switch(
                switch, source=source, credentials=credentials, walk_fn=walk_fn,
                port_views=loaded.ports, lock=runtime.lock, timeout_sec=runtime.timeout_sec,
                cli_text=text, renewer=runtime.renewer,
                gate_fn=effective_gate, icmp=icmp,
                on_gate=None if fixture_mode else _collect_gate,
            )
        finally:
            mac_seconds[switch.id] = round(time.monotonic() - started, 3)
            # 进度按**完成**计数。并发时按「开始」计数会在取数还早着的时候就报满。
            if on_progress is not None:
                on_progress({"switch_id": switch.id, "phase": "mac_done"})

    firmware = {switch.id: switch.firmware_version for switch in targets}
    # 端口名自检的数据（§5.1 端口名自检）：判定层不碰库，取块名这一步只能在这一层做。
    # 只读 `config_backups`，不连设备。
    config_names = latest_config_block_names(session, firmware)
    result = assemble_round(
        targets, ports=loaded.ports, ledger=loaded.ledger, authorized=loaded.authorized,
        fetch=fetch, runtime=runtime, now=moment, policies=policies,
        firmware_by_switch=firmware, round_id=round_id, workers=workers,
        open_blocks=open_blocks, block_effect=block_effect,
        drift_announced=drift_announced,
        config_names=config_names,
        order=order,
    )
    outcome = result.get("outcome")
    # 轮次号在**写状态之前**取，且一轮只取一次——旁路列降频与状态桶都要用同一个数。
    round_no = None
    if result.get("dispatched"):
        round_no = next_round_no_shared(session, runtime.redis)
        result["round_no"] = round_no
        # **负载两列（V7 §26.6，阶段 P4）**。`LOAD_POLL_ENABLED` 关着时这一段
        # 一行都不执行——不发 GET、不写列（§15.11.1 三关未过之前默认就是关）。
        # 只读**本轮门控通过且 MAC 采成功**的台：连基础列都答不上的台，再补两列
        # 只会把单包超时加进整轮，读回来的还是 0 行。
        load_by_switch: dict[int, dict] = {}
        result["load"] = {"enabled": False, "attempted": 0, "failed": 0,
                          "every": status_probe.load_every_rounds(),
                          "round_no": round_no, "error": None}
        if status_probe.load_poll_enabled() and not fixture_mode:
            load_by_switch, load_report = collect_loads(
                load_read_targets(targets, outcome),
                credentials_for=lambda switch: _probe_credentials(keys, switch),
                runtime=runtime, workers=workers, round_no=round_no,
                on_progress=on_progress,
            )
            load_report["enabled"] = True
            result["load"] = load_report
        result["status"] = _write_status(
            session,
            samples=gate_reports,
            terminals=outcome.terminals if outcome is not None else {},
            skipped=outcome.skipped if outcome is not None else {},
            unconfigured=unconfigured,
            now=moment,
            period_sec=period_sec,
            round_no=round_no,
            enabled=not fixture_mode,
            load_by_switch=load_by_switch,
        )
    if outcome is not None and outcome.settled is not None:
        from netpulse.binding_rules import binding_violation_events
        from netpulse.collect_health import stale_collect_events

        # **传本轮的 `period_sec`**（2026-11-02 修）：这里原先不传，事件侧一直吃
        # `DEFAULT_PERIOD_SEC=60`（阈值 120 秒），而横幅与状态滚动吃的是配置的 `P`
        # （现场 150 秒 → 阈值 300 秒）。**同一件事两把尺子**：一轮跑 400 秒时
        # 几乎每台每小时记一条 `collect_stale`（实测 6 小时 385 条），把「轮本来就长」
        # 报成「采集坏了」。
        # **复用同函数 line 1297 的局部变量，不再调一次 `configured_period()`**：
        # 一轮四百多秒，中途有人改 `P` 的话，本轮的滚动（line 1421 用的就是它）
        # 与事件会各用一个数。别处消费 `2×P` 判据的地方（`status_service` /
        # `alert_digest` / `httpapi` / `port_panel_service`）本来就都显式传了 `P`，
        # `stale_collect_events` 全仓只有这一个调用点。
        extra = stale_collect_events(session, switch_ids, moment,
                                     period_sec=period_sec)
        extra.extend(binding_violation_events(
            outcome.sightings, loaded.bindings,
            success_ids={sid for sid, kind in outcome.terminals.items() if kind == "success"},
        ))
        # 执行模式下 `enqueue` 由执行结果写事件，这里不再记「已判定、未投递」。
        result["events"] = decision_events(
            result["plan"], hold_enqueue=(execute_mode == "off"))
        persist_round(session, outcome, now=moment, authorized=loaded.authorized,
                      port_views=loaded.ports)
        drift = enforce_service.drift_events(result["plan"], open_blocks=open_blocks)
        persist_decision_events(session, list(result["events"]) + extra + drift, now=moment)
        # **旁路列按档位降频**（W2-1，V7 §4.3.8）：每台本轮要采哪几档，
        # 按 `round_no % N == switch_id % N` 错开；从没试过的档这轮必采。
        tier_by_switch: dict[int, tuple[str, ...]] = {}
        for switch in targets:
            tier_by_switch[switch.id] = tiers_for_switch(
                switch.id, round_no, switch.side_tiers_done,
            )

        def _columns_for(switch):
            labels = tier_by_switch.get(switch.id)
            if not labels:
                return None
            return columns_for_tiers(labels)

        walker = side_column_walker(
            column_fn=column_fn, walk_fn=walk_fn, keys=keys, side_walk=side_walk,
            columns_for=_columns_for,
        )
        side = {}
        if walker is not None:
            pending = [switch for switch in targets
                       if outcome.terminals.get(switch.id) == "success"]
            # 旁路列也按同一份 LPT 顺序派发：慢台在 MAC 段已经先跑，
            # 但旁路列的耗时并不跟 MAC 段同分布（W2-1 降频后它就是大头），
            # 所以这里同样按历史总耗时降序，不退回 `switch_id`。
            pending.sort(key=lambda switch: (dispatch_rank.get(switch.id, len(dispatch_rank)),
                                             switch.id))

            def _side_credentials(switch):
                if column_fn is not None:
                    return None
                if walk_fn is not None and keys is None:
                    return {
                        "ip_address": switch.ip_address,
                        "snmp_version": switch.snmp_version or "v2c",
                        "community": "fixture",
                    }
                return _probe_credentials(keys, switch)

            # **旁路列也进工人池**：真机 2026-10-20 复测里 MAC 段只用 36 秒，
            # 整轮却被旁路列拖到 19 分钟——一台读不回的设备在 16 列上各等 15 秒。
            # 旁路列不是结算输入（某列残了只跳过这一列），所以这里超时只记 `skipped`。
            walked = collect_side_blobs(
                pending, walker=walker, credentials_for=_side_credentials,
                timeout_sec=runtime.timeout_sec, workers=workers, on_progress=on_progress,
                lock=runtime.lock, renewer=runtime.renewer,
            )
            for switch_id, blob, error, seconds in walked:
                if error is not None:
                    report = {"skipped": ["side_walk"], "error": error}
                else:
                    try:
                        report = apply_side_columns(session, switch_id, blob, now=moment)
                    except Exception as exc:           # noqa: BLE001
                        report = {"skipped": ["side_walk"],
                                  "error": f"{type(exc).__name__}: {exc}"}
                side[switch_id] = {
                    "if_rows": report.get("if_rows", 0),
                    "svi_rows": report.get("svi_rows", 0),
                    "arp_filled": report.get("arp_filled", 0),
                    "lldp_rows": report.get("lldp_rows", 0),
                    "serial": report.get("serial"),
                    "skipped": list(report.get("skipped") or []),
                    "seconds": round(seconds, 3),
                }
                if error is not None:
                    side[switch_id]["error"] = error
                side_seconds[switch_id] = round(seconds, 3)
                if on_progress is not None:
                    on_progress({"switch_id": switch_id, "phase": "side_done",
                                 "report": side[switch_id]})
            # **记下本轮试过的档位**（W2-1）。记的是「试过」不是「成功」——
            # 试过但没走完的档位仍按自己的 N 轮重试，不会每轮都试。
            # 这一步必须在本轮结束前落库，否则下次重启会重新按「从没试过」处理。
            for switch in targets:
                labels = tier_by_switch.get(switch.id)
                if not labels:
                    continue
                merged = mark_tiers_done(switch.side_tiers_done, labels)
                if merged != (switch.side_tiers_done or ""):
                    switch.side_tiers_done = merged
        result["side"] = side
        result["side_tiers"] = {str(k): list(v) for k, v in sorted(tier_by_switch.items())}
        result["side_round_no"] = round_no
        # **锁模式记进轮次结果**（W2-2）。运维看到「这轮丢了一半设备」时，
        # 要能一眼看出是锁降级/Redis 抖了，还是设备真的有问题。
        result["lock_mode"] = lock_kind
        result["lock_degraded"] = bool(getattr(runtime.lock, "degraded", False))
        # **轮次锁那一半的可见性**（2026-11-02，V7 §2.4）。上面那对字段是 per-host 锁的，
        # 轮次锁此前没有任何对应物：它降级（回落成进程内锁）与续租失败都只发生在
        # `RoundLock` 内部，日志与库里一个字都不留——「锁看着活着、其实早易手」
        # 只能靠事后再去翻 TTL。
        if round_lock is not None:
            result["round_lock_degraded"] = bool(getattr(round_lock, "degraded", False))
            result["round_lock_renew_failed"] = bool(round_lock.renew_failed())
        skipped_ids = sorted(switch_id for switch_id, item in side.items() if item.get("error"))
        result["side_skipped"] = len(skipped_ids)
        result["side_skipped_ids"] = skipped_ids
        # 自动阻断**晚于本轮 MAC 结算**，也晚于旁路列回写（阻断效果判定要用新回写的
        # `admin_status`/`access_vlan`）。三者都完成之后才谈下发。
        #
        # **续租失败就不投递**（§2.4 第 4 条搬到轮次层面，2026-11-02）：
        # 轮次锁续租失败意味着租约到期、别的进程可能已经拿到同一把全局锁，
        # 也就是「两轮同时在跑」。这时下发等于**两台同时写一台设备**，
        # 而 `shutdown` 写错的后果比多采一遍重得多。
        # ⚠ **这里只挡下发，不挡结算**：`miss_rounds` 只在成功轮结算时更新是
        # 一条独立硬判据，放弃结算会把采样缺口做大，那是另一个设计（V7 §4.5）。
        #
        # 判据先算好再分支：`ENFORCE_MODE=off` 时本来就不下发，这时**不许**报
        # `enforce_held_round_lock`——把「开关关着」说成「锁挡的」是新增一类误诊
        # （与「决定 ≠ 故障」「人工停采不进异常事件」同一条口径）。
        decision = enforce_dispatch_decision(execute_mode=execute_mode,
                                            has_enqueue=bool(result["plan"].enqueue),
                                            round_lock=round_lock)
        if decision == HELD_BY_ROUND_LOCK:
            result["enforce_held_round_lock"] = True
        elif decision == DISPATCH_ENFORCE:
            result["enforce"] = _dispatch_enforce(
                session,
                result["plan"],
                targets=targets,
                policies=policies,
                firmware=firmware,
                open_blocks=open_blocks,
                keys=keys,
                now=moment,
                mode=execute_mode,
                channel_for=channel_for,
                lock=runtime.lock,
                renewer=runtime.renewer,
            )
    result["bound_skipped"] = loaded.bound_skipped
    result["timings"] = {
        str(switch_id): {"mac": mac_seconds.get(switch_id),
                         "side": side_seconds.get(switch_id)}
        for switch_id in sorted(set(mac_seconds) | set(side_seconds))
    }
    from netpulse.task_runs import record_round

    result["task_run"] = record_round(
        session,
        round_id=result.get("round_id") or "",
        started_at=moment,
        finished_at=datetime.now(timezone.utc),
        result=result,
    )
    return result
