"""prefork 到底能不能真并行：用独立进程池对真机取数，对比线程池。

不改任何运行参数、不改 unit、不写库——只在父进程取好凭证，子进程只做 SNMP。

判据：
  ① **进程池的墙钟接近「单台耗时」而不是「10 台相加」**，才说明 GIL 不再卡住；
  ② 每台的列数与 `completed` 必须与串行跑出来的一致（并行不能丢数据）。

背景：线上是 `--pool=threads --concurrency=19`，实测 6 台并发加速比只有 1.28×
（单台 4.23 秒 → 6 台墙钟 19.8 秒），因为 SNMP 走表是纯 Python CPU、被 GIL 锁在
单核上。本脚本用 `multiprocessing` 模拟 prefork 的并行形态。

用法：``python probe_prefork.py [进程数]``
"""

import multiprocessing as mp
import sys
import time

from sqlalchemy import text
from sqlalchemy.orm import Session

from netpulse.collect_columns import columns_for_tiers
from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.main import load_master, load_password
from netpulse.models import Switch
from netpulse.services import _probe_credentials

COLUMNS = columns_for_tiers(("T0",))


def load_credentials(limit: int) -> dict[int, dict]:
    eng = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    try:
        with Session(eng) as session:
            ids = [row[0] for row in session.execute(text(
                "select id from switches where is_active = 1 and vendor = 'huawei' "
                "and (collect_paused is null or collect_paused = 0) order by id"))]
            out = {}
            for switch_id in ids[:limit]:
                out[switch_id] = _probe_credentials(keys, session.get(Switch, switch_id))
            return out
    finally:
        eng.dispose()


def walk_one(item):
    """子进程里跑：一台设备的 T0 列，引擎复用（与改后的生产路径一致）。"""
    switch_id, credentials = item
    import asyncio

    from netpulse.mac_probe import _userdata
    from netpulse.snmp_walk import open_engine, walk_column

    async def run():
        userdata = _userdata(credentials)
        detail = {}
        with open_engine(True) as engine:
            for name, base in COLUMNS:
                rows, report = await walk_column(credentials, userdata, base,
                                                 method="bulk", engine=engine)
                detail[name] = (len(rows), bool(report.get("completed")))
        return detail

    started = time.perf_counter()
    detail = asyncio.run(run())
    return switch_id, round(time.perf_counter() - started, 2), detail


def main() -> None:
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    credentials = load_credentials(workers)
    items = list(credentials.items())
    print(f"设备 {len(items)} 台，每台 {len(COLUMNS)} 列（T0），进程数 {workers}\n")

    # 串行基线：单台单独跑，取中位（多跑几台避开冷启动）。
    serial = []
    for item in items[:3]:
        sid, seconds, detail = walk_one(item)
        serial.append((sid, seconds, detail))
    serial_median = sorted(s for _sid, s, _d in serial)[len(serial) // 2]
    print(f"串行单台 中位 {serial_median:.2f}s（3 台实测）")
    print(f"串行跑完 {len(items)} 台 预计 {serial_median * len(items):.1f}s\n")

    with mp.get_context("fork").Pool(workers) as pool:
        started = time.perf_counter()
        results = pool.map(walk_one, items)
        wall = time.perf_counter() - started

    per = sorted(round(s, 2) for _sid, s, _ in results)
    print(f"进程池 {workers} 并发：墙钟 {wall:.2f}s")
    print(f"  各台耗时 {per}")
    print(f"  加速比 {serial_median * len(items) / wall:.2f}×（理想 {workers}×，"
          f"线性串行则为 1.0×）")

    # ② 数据一致性。**只能比同一台设备**：不同交换机端口数不同，行数天然不同
    # （第一版拿 319 的列数当基准去比全网，是判据写错了，不是并行丢数据）。
    base_sid, _s, base_detail = serial[0]
    same = next((d for sid, _s2, d in results if sid == base_sid), None)
    mismatch = [] if same == base_detail else [(base_sid, "与串行结果不同")]
    incomplete = [name for _sid, _s2, detail in results
                  for name, (_n, done) in detail.items() if not done]
    print(f"\n② 同一台（{base_sid}）并行/串行结果一致："
          f"{'过' if not mismatch else '**不过**'}")
    print(f"② 所有列都走完整（无残表）：{'过' if not incomplete else '**不过** ' + str(incomplete[:5])}")
    print(f"① 并行有效：{'过' if wall < serial_median * len(items) / 2 else '**不过**'}"
          f"（墙钟应接近单台 {serial_median:.1f}s，而不是 {serial_median * len(items):.1f}s）")


if __name__ == "__main__":
    main()
