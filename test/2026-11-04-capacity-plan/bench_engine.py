"""验证「每列新建 SnmpEngine」在 `--pool=threads` 下是不是被 GIL 串行化。

2026-11-04 的现象：同一批 19 列，单独一个进程里 31 秒；采集 worker（19 线程）里
每台光旁路列就 60 秒。差别只有并发方式，所以先量「建引擎」这件纯 Python 工作
在多线程下到底还能不能并行。

用法：
    cd backend && PYTHONPATH=. .venv/bin/python ../test/2026-11-04-capacity-plan/bench_engine.py
"""

import statistics
import threading
import time

from pysnmp.hlapi.v3arch.asyncio import SnmpEngine


def make_one() -> float:
    began = time.monotonic()
    SnmpEngine()
    return time.monotonic() - began


def serial(n: int) -> float:
    began = time.monotonic()
    for _ in range(n):
        make_one()
    return time.monotonic() - began


def parallel(n: int) -> float:
    times: list[float] = []
    lock = threading.Lock()

    def work():
        value = make_one()
        with lock:
            times.append(value)

    threads = [threading.Thread(target=work) for _ in range(n)]
    began = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return time.monotonic() - began


def main() -> int:
    n = 8
    single = [make_one() for _ in range(3)]
    print(f"单个引擎创建：{statistics.median(single) * 1000:.0f} ms（{n} 次取中位）")
    s = serial(n)
    p = parallel(n)
    print(f"串行建 {n} 个：{s:.2f}s（平均 {s / n * 1000:.0f} ms/个）")
    print(f"{n} 线程各建 1 个：{p:.2f}s（平均 {p / n * 1000:.0f} ms/个）")
    print(f"并行加速比 {s / p:.2f}× —— 接近 1 就是被 GIL 串行化，"
          f"接近 {n} 说明能真并行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
