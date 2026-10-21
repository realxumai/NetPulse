"""一轮 barrier。五种终态收齐才结算。不把还在跑的交换机改成失败。

**并发安全（2026-10-20，3-1）**：`run_round` 现在是工人池，`mark` 会从多个线程进来。
`check -> remove -> assign` 三步必须原子，否则同一台设备被两个线程标记时，
后一个 `remove` 抛 `KeyError`，而这台设备的终态已经写到一半。`ready` 与
`success_ids` 也要读同一把锁，避免结算看到「waiting 已空、outcomes 还没写」的中间态。
"""

import threading

TERMINALS = frozenset({"success", "failure", "drop", "timeout", "circuit"})


class RoundBusy(Exception):
    pass


class CollectRound:
    def __init__(self, round_id: str, switch_ids: set[int], already_open: set[int]):
        unknown = already_open - switch_ids
        if unknown:
            raise ValueError("circuit switch is not in this round")
        self.round_id = round_id
        self.outcomes = {switch_id: "circuit" for switch_id in already_open}
        self.waiting = set(switch_ids) - already_open
        self._lock = threading.Lock()

    def mark(self, switch_id: int, kind: str) -> None:
        if kind not in TERMINALS or kind == "circuit":
            raise ValueError("terminal must be recorded by the task, circuit is pre-marked")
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

    def start(self, round_id: str, switch_ids: set[int],
              already_open: set[int] | None = None) -> CollectRound:
        with self._lock:
            if self.current is not None and not self.current.ready():
                raise RoundBusy(self.current.round_id)
            self.current = CollectRound(round_id, switch_ids, already_open or set())
            return self.current
