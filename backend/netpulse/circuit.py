"""熔断。丢弃不计数也不清零。一次成功清零。"""

CIRCUIT_FAILS = 5
BACKOFF_CAP_SEC = 15 * 60


def next_fail_count(fail_count: int, kind: str) -> int:
    if kind == "drop":
        return fail_count
    if kind in ("failure", "timeout"):
        return fail_count + 1
    if kind == "success":
        return 0
    raise ValueError(kind)


def circuit_open(fail_count: int) -> bool:
    return fail_count >= CIRCUIT_FAILS


def backoff_seconds(period_sec: int, k: int) -> int:
    """k 从 0 起。打开熔断的那一次是 k=0，即休息 P 秒。"""
    if period_sec <= 0 or k < 0:
        raise ValueError("bad backoff")
    return min(period_sec * (2**k), BACKOFF_CAP_SEC)
