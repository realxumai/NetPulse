"""向导初值。15 秒只是占位，不是 T_snmp，也不是建议 W。"""

import math

T_ONBOARD_SEC = 15


def w_init(n: int, period_sec: int) -> int:
    if n < 0 or period_sec <= 0:
        raise ValueError("bad wizard input")
    return max(1, math.ceil(n * T_ONBOARD_SEC / period_sec / 0.7))
