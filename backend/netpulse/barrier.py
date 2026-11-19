"""一轮 barrier。六种终态收齐才结算。不把还在跑的交换机改成失败。

## 为什么没有「投递前预置终态」了（2026-10-29，V7 §10.1）

自动熔断已撤销，所以**没有任何设备会在投递前就拿到终态**——每一台都真的走了一次
门控。原来那个 `already_open` 参数（给熔断设备预置 `circuit`）随之一并删掉：
留着它就是给「跳过某台」留了一个入口，而 §10.1 明确禁止任何跨轮跳过。

**不可达是这一轮的结果，不是设备身上的状态**：门控判出来的两种不可达
（`unreachable` / `unreachable_snmp`）照样是本轮的终态，下一轮从零开始重新试。

**并发安全（2026-10-20，3-1）**：`run_round` 用工人池取数，但归并阶段是单线程
顺序 `mark`（`collect_round.run_round` 收齐 `pool.map` 结果后才调）；锁保留为防御。
`check -> remove -> assign` 三步必须原子，否则同一台设备被两个线程标记时，
后一个 `remove` 抛 `KeyError`，而这台设备的终态已经写到一半。`ready` 与
`success_ids` 也要读同一把锁，避免结算看到「waiting 已空、outcomes 还没写」的中间态。
"""

import threading

TERMINALS = frozenset({
    "success", "failure", "drop", "timeout",
    "unreachable",       # ICMP 与 SNMP 都不通
    "unreachable_snmp",  # ICMP 通、SNMP 不通
})


class RoundBusy(Exception):
    pass


class CollectRound:
    def __init__(self, round_id: str, switch_ids: set[int]):
        self.round_id = round_id
        self.outcomes: dict[int, str] = {}
        self.waiting = set(switch_ids)
        self._lock = threading.Lock()

    def mark(self, switch_id: int, kind: str) -> None:
        if kind not in TERMINALS:
            raise ValueError(f"unknown terminal: {kind}")
        with self._lock:
            if switch_id not in self.waiting:
                raise KeyError(switch_id)
            # **先写终态再移出 waiting**：反过来的话 `ready()` 可能先看到空集，
            # 调用方随即去读 `success_ids()`，而那台设备的终态还没落。
            self.outcomes[switch_id] = kind
            self.waiting.remove(switch_id)

    def ready(self) -> bool:
        with self._lock:
            return not self.waiting

    def success_ids(self) -> set[int]:
        with self._lock:
            return {switch_id for switch_id, kind in self.outcomes.items()
                    if kind == "success"}


class RoundGate:
    def __init__(self):
        self.current: CollectRound | None = None
        self._lock = threading.Lock()

    def start(self, round_id: str, switch_ids: set[int]) -> CollectRound:
        with self._lock:
            if self.current is not None and not self.current.ready():
                raise RoundBusy(self.current.round_id)
            self.current = CollectRound(round_id, switch_ids)
            return self.current
