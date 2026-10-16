"""一轮采集的编排与时序：逐台回调**只入缓冲**，barrier 收齐才结算。

## 为什么把编排和并发调度分开

AGENTS.md 要求「采集 worker 共用一个 `collect` 队列，**禁止按 IP 哈希到固定队列**」——
那是**队列与并发**的事，交给 celery task。本模块只管**一轮之内的时间顺序**：

    投递 → 逐台回调（只写终态与 sightings，**不结算**） → 全部终态 → 结算一次

**这一层不含数据库、不含 celery、不含网络**，所以能完全离线验——
判据用 `fixtures/rounds_sequence_observed.json`（**真机派生的相邻抓取**），
而不是造一份「看起来像」的时序。

## 五条不可回退的约束（AGENTS.md 原文对应）

| # | 约束 | 本模块怎么保证 |
|---|---|---|
| 1 | **自动阻断必须晚于本轮 MAC 结算** | `run_round` **不投递任何 enforce**，只返回结算结果与一个 `enqueue_enforce` 提示位。投递是调用方的事，且必须在拿到 `SettleOutcome` 之后 |
| 2 | **单台回调只入缓冲**，不得给「本表没有的 MAC」加一 | `fetch` 的返回值直接进 `sightings`，**回调路径里没有任何一处碰 `LedgerRow.miss_rounds`** |
| 3 | **`miss_rounds` 只在一轮成功采集结算时更新** | `settle` 的 `success_ids` 由 barrier 给出，失败/丢弃/超时/熔断**不在其中** |
| 4 | **五种终态**，熔断在投递前就记为终态 | `TERMINALS = success/failure/drop/timeout/circuit`；`circuit` 由 `already_open` 预置，`waiting` 里不含它 |
| 5 | **上一轮 barrier 未结束时不投下一轮** | `start_round` 在 `gate.current` 未 ready 时抛 `RoundBusy`，**不做任何取数** |

## 还要守两条本模块特有的

6. **熔断的设备不在分母里**——`barrier` 的分母是「本轮 `vendor=huawei` 且 `is_active` 的设备」，
   而熔断设备**已经在跑**，不能重复投递，也不能等它。
7. **`fetch` 抛什么不影响其余设备**——一台失败记 `failure`，其余照常；
   **一台的失败绝不能把整轮记成失败**。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from netpulse.barrier import CollectRound, RoundGate
from netpulse.settlement import LedgerRow, PortState, Sighting, SettleOutcome, settle

# 一台取数的失败分类。**与 barrier 的五种终态对齐**，不要自己发明。
# 键是**失败原因**，不是异常类名——理由见 `terminal_of`。
FAILURE_TO_TERMINAL = {
    "partial_walk": "failure",       # 残表：§4.3.3「残表不能进结算」
    "tier_exhausted": "failure",     # 阶梯全落空
    "bridge_port_unmapped": "failure",
    "qbridge_index_unknown": "failure",
    "no_credentials": "failure",
    "timeout": "timeout",
    "not_ready": "drop",             # mac_source 还是 unknown/cli —— 不是失败，是「不采」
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


def start_round(gate: RoundGate, round_id: str, switch_ids: set[int],
                already_open: set[int] | None = None) -> CollectRound:
    """开一轮。**上一轮没收齐就抛 `RoundBusy`，此处不做任何取数。**

    `already_open` 是熔断中的设备：它们**在投递前就已是终态 `circuit`**，
    所以既不在 `waiting` 里，也不该被重复投递（约束 4 与 6）。
    """
    return gate.start(round_id, set(switch_ids), already_open or set())


def run_round(barrier: CollectRound, *, fetch, ledger: list[LedgerRow],
              period_sec: int, whitelisted: set[str] | None = None,
              ports: list[PortState] | None = None) -> RoundOutcome:
    """逐台取数 → 全部终态 → **结算一次**。

    `fetch(switch_id) -> list[Sighting]`：单台取数。**它抛异常不影响其余设备**
    （约束 7）；抛什么按 `FAILURE_TO_TERMINAL` 归类。
    **回调路径里不碰 `miss_rounds`、不刷新 `last_collect_time`、不投递 enforce**。
    """
    outcome = RoundOutcome(round_id=barrier.round_id, barrier=barrier)
    outcome.terminals.update(barrier.outcomes)          # 熔断的预置终态

    for switch_id in sorted(barrier.waiting):
        try:
            sightings = fetch(switch_id)
        except FetchNotReady as exc:
            outcome.terminals[switch_id] = "drop"
            outcome.skipped[switch_id] = {"terminal": "drop", "reason": "not_ready",
                                          "detail": str(exc)}
            barrier.mark(switch_id, "drop")
            continue
        except Exception as exc:                       # noqa: BLE001
            kind = terminal_of(exc)
            outcome.terminals[switch_id] = kind
            outcome.skipped[switch_id] = {"terminal": kind,
                                          "reason": getattr(exc, "reason", None)
                                          or type(exc).__name__,
                                          "detail": str(exc)[:300]}
            barrier.mark(switch_id, kind)
            continue
        outcome.sightings.extend(sightings)            # **只入缓冲**
        outcome.terminals[switch_id] = "success"
        barrier.mark(switch_id, "success")

    # **五种终态收齐才结算**（约束 3、5）。没收齐说明有任务没回音——不猜、不补。
    if not barrier.ready():
        return outcome

    outcome.settled = settle(
        rows=ledger,
        sightings=outcome.sightings,
        success_ids=barrier.success_ids(),
        period_sec=period_sec,
        whitelisted=whitelisted,
        ports=ports,
    )
    return outcome