"""一轮采集的编排与时序：逐台回调**只入缓冲**，barrier 收齐才结算。

## 为什么把编排和并发调度分开

AGENTS.md 要求「采集 worker 共用一个 `collect` 队列，**禁止按 IP 哈希到固定队列**」——
那是**队列与并发**的事，交给 celery task。本模块只管**一轮之内的时间顺序**：

    投递 → 逐台回调（只写终态与 sightings，**不结算**） → 全部终态 → 结算一次

**这一层不含数据库、不含 celery、不含网络**，所以能完全离线验——
判据用 `fixtures/rounds_sequence_observed.json`（**真机派生的相邻抓取**），
而不是造一份「看起来像」的时序。

## 六条不可回退的约束（AGENTS.md 原文对应）

| # | 约束 | 本模块怎么保证 |
|---|---|---|
| 1 | **自动阻断必须晚于本轮 MAC 结算** | `run_round` **不投递任何 enforce**，只返回结算结果与一个 `enqueue_enforce` 提示位。投递是调用方的事，且必须在拿到 `SettleOutcome` 之后 |
| 2 | **单台回调只入缓冲**，不得给「本表没有的 MAC」加一 | `fetch` 的返回值直接进 `sightings`，**回调路径里没有任何一处碰 `LedgerRow.miss_rounds`** |
| 3 | **`miss_rounds` 只在一轮成功采集结算时更新** | `settle` 的 `success_ids` 由 barrier 给出，失败/丢弃/超时/不可达**不在其中** |
| 4 | **六种终态**，没有「投递前预置」 | `TERMINALS = success/failure/drop/timeout/unreachable/unreachable_snmp`；**每一台都真的走过门控**，自动熔断已按 §10.1 撤销 |
| 5 | **上一轮 barrier 未结束时不投下一轮** | `start_round` 在 `gate.current` 未 ready 时抛 `RoundBusy`，**不做任何取数** |
| 6 | **门控不通过的设备不进结算** | 两种不可达都是终态；它们没有 sightings，`success_ids` 里也没有它们 |
| 7 | **`fetch` 抛什么不影响其余设备** | 一台失败记 `failure`，其余照常；**一台的失败绝不能把整轮记成失败** |

## 并发（2026-10-20，计划 3-1）

`run_round(..., workers=W)` 用工人池同时取 W 台，`W` 来自 `COLLECT_REPLICAS`
（§2.5 的并发度，不是每台再乘一次的系数）。三条不能因为并发而变：

- **结算仍然只做一次**，且在**所有终态收齐之后**。池子 `join` 完才走 `settle`。
- **归并顺序只由 `switch_id` 决定**，不由完成先后决定——
  `settle` 对「同一 MAC 出现在两台」判 `mac_flap`，输入顺序变了结果可能跟着变。
- **没有预置终态**：每一台都进池子，都要真的走一次门控。

`W` 是**设备并发数**，不是 `K_ssh`：一台走 CLI 的回退合并进它自己那次取数，
不额外乘系数（AGENTS.md「并发度分两项」）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from netpulse.barrier import CollectRound, RoundGate
from netpulse.settlement import LedgerRow, PortState, Sighting, SettleOutcome, settle

# 一台取数的失败分类。**与 barrier 的终态集合对齐**，不要自己发明。
# 键是**失败原因**，不是异常类名——理由见 `terminal_of`。
FAILURE_TO_TERMINAL = {
    "partial_walk": "failure",       # 残表：§4.3.3「残表不能进结算」
    "tier_exhausted": "failure",     # 阶梯全落空
    "bridge_port_unmapped": "failure",
    "qbridge_index_unknown": "failure",
    "no_credentials": "failure",
    "timeout": "timeout",
    "not_ready": "drop",             # mac_source 还是 unknown —— 不是失败，是「不采」
    "cli_parse": "failure",
    "cli_incomplete": "failure",
    # SSH 连不上 / 读不回。与 cli_parse 分开：一个是通道问题，一个是设备或模板问题。
    "cli_connect": "failure",
    # 门控的两种不可达（§10.1、§26.3）。**必须分开**：前者说明这台设备答不上来，
    # 后者说明设备在转发流量、只是监控这一路断了——页面上是两句不同的话。
    "unreachable": "unreachable",
    "unreachable_snmp": "unreachable_snmp",
}


def terminal_of(exc: BaseException) -> str:
    """异常 → 终态。**只看异常自带的 `reason`，不按类名猜。**

    第一版是 `FAILURE_TO_TERMINAL.get(type(exc).__name__)`，于是查不到、
    全部落进 `failure`——**超时被记成失败**，而超时与失败在
    `last_collect_time` 与轮次统计上要分开看。

    按类名猜还有一个更坏的后果：改个类名（`TimeoutError` → `DeviceTimeout`）
    就静默改了终态归类，**没有任何测试会红**。
    """
    reason = getattr(exc, "reason", None)
    if reason is None:
        return "failure"
    return FAILURE_TO_TERMINAL.get(reason, "failure")


class FetchNotReady(Exception):
    """这台还不能采（`mac_source` 未探测、凭证缺失等）—— 归 `drop`，不归 `failure`。

    **两者必须分开**：前者说明「我们还没准备好采它」，后者说明「采了但没成」。
    混起来会让探测覆盖率的问题看起来像设备故障。
    """

    reason = "not_ready"


@dataclass
class RoundOutcome:
    round_id: str
    terminals: dict[int, str] = field(default_factory=dict)
    sightings: list[Sighting] = field(default_factory=list)
    skipped: dict[int, dict] = field(default_factory=dict)
    barrier: CollectRound | None = None
    settled: SettleOutcome | None = None

    @property
    def success_ids(self) -> set[int]:
        return {sid for sid, kind in self.terminals.items() if kind == "success"}

    @property
    def ready(self) -> bool:
        return bool(self.barrier) and self.barrier.ready()

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for kind in self.terminals.values():
            out[kind] = out.get(kind, 0) + 1
        return out


def start_round(gate: RoundGate, round_id: str, switch_ids: set[int]) -> CollectRound:
    """开一轮。**上一轮没收齐就抛 `RoundBusy`，此处不做任何取数。**

    没有 `already_open` 了：自动熔断已撤销（§10.1），**每一台都要真的走一次门控**。
    """
    return gate.start(round_id, set(switch_ids))


def run_round(barrier: CollectRound, *, fetch, ledger: list[LedgerRow],
              period_sec: int, whitelisted: set[str] | None = None,
              ports: list[PortState] | None = None,
              workers: int = 1, order: list[int] | None = None,
              settle_fn=None) -> RoundOutcome:
    """逐台取数 → 全部终态 → **结算一次**。

    `fetch(switch_id) -> list[Sighting]`：单台取数。**它抛异常不影响其余设备**
    （约束 7）；抛什么按 `FAILURE_TO_TERMINAL` 归类。
    **回调路径里不碰 `miss_rounds`、不刷新 `last_collect_time`、不投递 enforce**。

    `workers`：同时取数的设备数。`<=1` 就是原来的串行语义（离线夹具与单测走这条）。
    `fetch` 会被多个线程同时调用，所以它**必须是线程安全的**：不碰 SQLAlchemy
    `Session`、不写共享可变状态。`run_collect_round` 里传进来的闭包只读设备对象与
    解密后的凭证，不查库。

    `order`：**投递顺序**（LPT，慢的排前面）。`None` 或空就是原来的按 `switch_id` 升序。
    它只决定 `pool.map` 的入池顺序，**不影响归并顺序**——`sightings` 仍按 `switch_id`
    排（同一 MAC 出现在两台时要判 `mac_flap`，输入顺序变了结果会变）。
    """
    outcome = RoundOutcome(round_id=barrier.round_id, barrier=barrier)

    pending = sorted(barrier.waiting)
    if order:
        rank = {switch_id: index for index, switch_id in enumerate(order)}
        pending.sort(key=lambda switch_id: (rank.get(switch_id, len(rank)), switch_id))
    size = max(1, int(workers))

    def _one(switch_id: int):
        """一台取数。**这里把异常收干净**——`pool.map` 会把异常抛回调用方。"""
        try:
            return switch_id, "success", fetch(switch_id), None
        except FetchNotReady as exc:
            return switch_id, "drop", [], {"terminal": "drop", "reason": "not_ready",
                                           "detail": str(exc)}
        except Exception as exc:                       # noqa: BLE001
            kind = terminal_of(exc)
            return switch_id, kind, [], {
                "terminal": kind,
                "reason": getattr(exc, "reason", None) or type(exc).__name__,
                "detail": str(exc)[:300],
            }

    if size == 1 or len(pending) <= 1:
        done = [_one(switch_id) for switch_id in pending]
    else:
        with ThreadPoolExecutor(max_workers=min(size, len(pending)),
                                thread_name_prefix="collect") as pool:
            done = list(pool.map(_one, pending))

    # **归并顺序只由 switch_id 决定**，与完成先后无关（见模块 docstring）。
    for switch_id, kind, sightings, skipped in sorted(done, key=lambda item: item[0]):
        if skipped is not None:
            outcome.skipped[switch_id] = skipped
        else:
            outcome.sightings.extend(sightings)        # **只入缓冲**
        outcome.terminals[switch_id] = kind
        barrier.mark(switch_id, kind)

    # **终态收齐才结算**（约束 3、5）。没收齐说明有任务没回音——不猜、不补。
    if not barrier.ready():
        return outcome

    # **单设备轮询注入 `settle_switch`**（2026-11-03）：它要额外的 2P 跨设备窗口，
    # 而整轮路径继续用默认的 `settle`。两条路径共用"收齐才结算"这一层。
    settle_impl = settle_fn or settle
    outcome.settled = settle_impl(
        rows=ledger,
        sightings=outcome.sightings,
        success_ids=barrier.success_ids(),
        period_sec=period_sec,
        whitelisted=whitelisted,
        ports=ports,
    )
    return outcome