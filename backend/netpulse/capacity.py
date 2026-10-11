"""§15.2 的调度核算。T 必须由调用方传入，这里不填 15 秒或 4 秒。"""


def schedule_gap(t_rounds: list[float], worker_count: int) -> float:
    """S = Σ(T_round) / W。不把 T 乘上 K。"""
    if worker_count < 1:
        raise ValueError("W")
    if not t_rounds or any(t is None or t < 0 for t in t_rounds):
        raise ValueError("T_round required")
    return sum(t_rounds) / worker_count


def within_period(t_rounds: list[float], period_sec: float, worker_count: int) -> bool:
    if period_sec <= 0:
        raise ValueError("P")
    return schedule_gap(t_rounds, worker_count) <= period_sec
