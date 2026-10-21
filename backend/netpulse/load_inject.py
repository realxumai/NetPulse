"""用已经落盘的耗时做调度注入。不连接设备，也不据此给出建议副本数。"""

from __future__ import annotations

COLLECT_TIMEOUT_SEC = 60.0


def classify_durations(durations: dict[int, float], *, timeout_sec: float = COLLECT_TIMEOUT_SEC) -> dict:
    """单台耗时超过墙钟上限记 `timeout`。数字来自夹具或调用方，不在这里 sleep。"""
    timeouts = sorted(switch_id for switch_id, seconds in durations.items() if seconds > timeout_sec)
    peak = max(durations.values()) if durations else 0.0
    return {"timeout_ids": timeouts, "max_sec": peak, "within_timeout": not timeouts}


def host_lock_wait(held_until: float, arrival: float, duration: float) -> tuple[float, float]:
    """同一台的第二轮要等锁。返回 (等待秒数, 释放时刻)。"""
    start = arrival if arrival >= held_until else held_until
    return start - arrival, start + duration
