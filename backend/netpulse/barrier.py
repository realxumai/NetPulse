"""一轮 barrier。五种终态收齐才结算。不把还在跑的交换机改成失败。"""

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

    def mark(self, switch_id: int, kind: str) -> None:
        if kind not in TERMINALS or kind == "circuit":
            raise ValueError("terminal must be recorded by the task, circuit is pre-marked")
        if switch_id not in self.waiting:
            raise KeyError(switch_id)
        self.waiting.remove(switch_id)
        self.outcomes[switch_id] = kind

    def ready(self) -> bool:
        return not self.waiting

    def success_ids(self) -> set[int]:
        return {switch_id for switch_id, kind in self.outcomes.items() if kind == "success"}


class RoundGate:
    def __init__(self):
        self.current: CollectRound | None = None

    def start(self, round_id: str, switch_ids: set[int], already_open: set[int] | None = None) -> CollectRound:
        if self.current is not None and not self.current.ready():
            raise RoundBusy(self.current.round_id)
        self.current = CollectRound(round_id, switch_ids, already_open or set())
        return self.current
