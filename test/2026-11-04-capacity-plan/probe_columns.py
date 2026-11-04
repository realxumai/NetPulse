"""对真机做**只读**逐列计时，定位单台轮询的时间分布。

只发 SNMP walk（`method="bulk"`），不写库、不结算、不下发任何命令。

用法：
    cd backend && PYTHONPATH=. .venv/bin/python ../test/2026-11-04-capacity-plan/probe_columns.py <switch_id> [switch_id ...]

输出：每台每列的耗时、行数、停止原因（`end_of_column` / `timeout` / `error`）。
"""

import asyncio
import os
import sys
import time

from sqlalchemy.orm import Session

from netpulse.collect_columns import SIDE_COLUMNS
from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.main import load_master, load_password
from netpulse.mac_probe import _userdata
from netpulse.models import Switch
from netpulse.services import _probe_credentials
from netpulse.snmp_walk import walk_column


async def time_columns(credentials: dict, columns) -> list[tuple[str, float, int, str]]:
    userdata = _userdata(credentials)
    out = []
    for name, base in columns:
        sink: list = []
        started = time.monotonic()
        try:
            _rows, report = await walk_column(
                credentials, userdata, base, method="bulk",
                row_sink=lambda oid, value, sink=sink: sink.append(1))
            reason = report.get("stop_reason") or ("completed" if report.get("completed") else "?")
        except Exception as exc:                     # noqa: BLE001
            reason = f"exception {type(exc).__name__}"
        out.append((name, round(time.monotonic() - started, 2), len(sink), reason))
        print(f"  {name:16s} {out[-1][1]:7.2f}s  {out[-1][2]:5d} 行  {reason}", flush=True)
    return out


def main(ids: list[int]) -> int:
    engine = make_engine(load_password())
    total_all = []
    with Session(engine) as session:
        for switch_id in ids:
            switch = session.get(Switch, switch_id)
            if switch is None:
                print(f"switch {switch_id} 不存在")
                continue
            keys = load_keys(load_master().decode("ascii"))
            credentials = _probe_credentials(keys, switch)
            print(f"\n== switch {switch.id} {switch.name} ({switch.ip_address}) ==",
                  flush=True)
            began = time.monotonic()
            rows = asyncio.run(time_columns(credentials, SIDE_COLUMNS))
            wall = time.monotonic() - began
            slow = [r for r in rows if r[1] >= 3.0]
            print(f"  合计 {wall:.1f}s，其中 ≥3s 的列 {len(slow)} 个："
                  f"{[(n, s, r) for n, s, _c, r in slow]}", flush=True)
            total_all.append((switch.name, round(wall, 1), len(slow)))
    engine.dispose()
    print("\n=== 汇总 ===")
    for name, wall, slow in total_all:
        print(f"{name}: 19 列合计 {wall}s，慢列 {slow} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main([int(x) for x in sys.argv[1:]] or [1]))
