"""引擎复用到底能省多少，以及它在 PySNMP 里是否安全。

只读脚本：不写库、不改任何配置，只对一台真机做 walk。

三种模式走**同一批列**：

  A 现状   每列 `SnmpEngine()` + 每列新建 `UdpTransportTarget`
  B 半复用 一个引擎走完所有列，transport 仍每列新建
  C 全复用 一个引擎 + 一个 transport 走完所有列

判据（不满足就是不能上）：
  ① C 的行数必须与 A **逐列相等**（复用不能丢数据）；
  ② 三者的 `completed` 必须一致（复用不能把残表变成整表）；
  ③ C 的耗时明显低于 A，否则这次改动没有意义。

用法：``python probe_engine_reuse.py <switch_id> [列档位 T0|ALL]``
"""

import asyncio
import sys
import time

from sqlalchemy.orm import Session

from netpulse.collect_columns import SIDE_COLUMNS, columns_for_tiers
from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.main import load_master, load_password
from netpulse.models import Switch
from netpulse.services import _probe_credentials
from netpulse.snmp_walk import walk_column


def credentials_for(switch_id: int) -> dict:
    eng = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    try:
        with Session(eng) as session:
            switch = session.get(Switch, switch_id)
            if switch is None:
                raise SystemExit(f"设备 {switch_id} 不存在")
            print(f"设备 {switch.id} {switch.name} {switch.ip_address}")
            return _probe_credentials(keys, switch)
    finally:
        eng.dispose()


async def run_mode(mode: str, credentials: dict, columns) -> dict:
    from pysnmp.hlapi.v3arch.asyncio import SnmpEngine, UdpTransportTarget
    from netpulse.mac_probe import _userdata

    userdata = _userdata(credentials)
    engine = SnmpEngine() if mode in ("B", "C") else None
    transport = None
    if mode == "C":
        transport = await UdpTransportTarget.create(
            (credentials["ip_address"], 161), timeout=8.0, retries=1)
    result = {"rows": {}, "completed": {}, "seconds": 0.0}
    started = time.perf_counter()
    try:
        for name, base in columns:
            rows, report = await walk_column(
                credentials, userdata, base, method="bulk",
                engine=engine, transport=transport if mode == "C" else None,
            )
            result["rows"][name] = len(rows)
            result["completed"][name] = bool(report.get("completed"))
    finally:
        if engine is not None:
            engine.close_dispatcher()
    result["seconds"] = round(time.perf_counter() - started, 2)
    return result


def main() -> None:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 848
    scope = sys.argv[2] if len(sys.argv) > 2 else "T0"
    columns = columns_for_tiers(("T0",)) if scope == "T0" else SIDE_COLUMNS
    credentials = credentials_for(switch_id)
    print(f"列数 {len(columns)}（{scope}）\n")

    # 冷启动不计：先空跑一轮 A，让 DNS / socket / import 都热起来。
    asyncio.run(run_mode("A", credentials, columns))
    results = {}
    for mode, label in (("A", "现状：每列新建引擎"), ("B", "复用引擎"), ("C", "复用引擎+transport")):
        results[mode] = asyncio.run(run_mode(mode, credentials, columns))
        print(f"{mode} {label:20s} 耗时 {results[mode]['seconds']:6.2f}s", flush=True)

    base = results["A"]
    print("\n逐列对拍（A 为基准）：")
    ok = True
    for name, _base in columns:
        row = [f"{m}={results[m]['rows'][name]}行/{'完' if results[m]['completed'][name] else '残'}"
               for m in ("A", "B", "C")]
        same = (results["B"]["rows"][name] == base["rows"][name]
                and results["C"]["rows"][name] == base["rows"][name])
        done_same = (results["B"]["completed"][name] == base["completed"][name]
                     and results["C"]["completed"][name] == base["completed"][name])
        flag = "  " if same and done_same else "**"
        if not (same and done_same):
            ok = False
        print(f"  {flag} {name:16s} " + "  ".join(row))

    speedup_b = base["seconds"] / results["B"]["seconds"] if results["B"]["seconds"] else 0
    speedup_c = base["seconds"] / results["C"]["seconds"] if results["C"]["seconds"] else 0
    print(f"\n加速比：B {speedup_b:.2f}×，C {speedup_c:.2f}×")
    print("① 行数一致:", "过" if ok else "**不过**")
    print("③ 有收益:", "过" if speedup_c > 1.15 else "**不过**（提升不足 15%，不值得改）")


if __name__ == "__main__":
    main()
