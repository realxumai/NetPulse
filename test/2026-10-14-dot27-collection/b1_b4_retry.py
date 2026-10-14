"""重测 B1（20 轮 T_snmp，**正确口径**）+ 补 B4 的 Q-BRIDGE 落点判定。

## 为什么要重测 B1

上一脚本 `collect_dot27.py` 的 20 轮是**错口径**，两处都错：

1. 私有列用了 2011 那棵的 OID，而本机的私有 MIB 在 **56813** 那棵
   （`private_trees.json` 已证实：2011 三列全 0 行、56813 三列 8/52/52 行）。
   于是「MAC」与「端口映射」两列读的是不存在的子树，恒 0 行。
2. 口径里含「端口映射」这一列，而 **V7 §4.3.4 的选择规则第 1 条**已经定论：
   `mac_source = 'snmp_l2mam'` 的设备**不读任何映射列**——MAC 表返回的就是 ifIndex。

第 2 点顺带暴露一个口径不一致：10-13 的全网测量脚本 `measure_fleet_t_snmp.py`
的 `pick()` 对 `snmp_l2mam` 设备是**读**私有映射列的，比 §4.3.4 的定论多一列。
那列只要 0.10–0.35 秒，影响不大，但**全网 21 台的样本口径因此偏保守**，
容量表里要注明，不要拿它与本机的 6 列样本直接比。

## 本轮口径（6 列，与 §4.3.4 一致）

    MAC     1.3.6.1.4.1.56813.5.25.42.2.1.3.1.4      私有 FDB（56813 那棵）
    ARP     1.3.6.1.2.1.4.22.1.2
    接口名  1.3.6.1.2.1.31.1.1.1.1
    接口状态 1.3.6.1.2.1.2.2.1.8
    PVID    1.3.6.1.2.1.17.7.1.4.5.1.1               Q-BRIDGE（私有 PVID 列按 pick 不读）
    LLDP    1.0.8802.1.1.2.1.4.1.1.4

## B4 要回答的

Q-BRIDGE `dot1qTpFdbPort` 在本机 walk 完 0 行，但 `completed=True`。
**「表存在但空」与「表不存在，GETBULK 直接越过去」在 walk 的返回值上长得一模一样。**
走一步 GETNEXT 看落点才能分：落点还在 `…17.7.` 里说明表在；跳出去说明子树没有。
这决定 A1 那条缺口能不能算「补上第一个样本」。

只读。
"""

import asyncio
import json
import math
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-14-dot27-collection"
sys.path.insert(0, str(ROOT / "backend"))

sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402
from netpulse.checks import L2MAM_FDB_PORTS, QBRIDGE_FDB_PORT  # noqa: E402

SWITCH_ID = 3172
METHOD = "bulk"
REPEATS = 20

# 6 列口径，OID 出处见模块 docstring
ROUND = [
    ("mac", L2MAM_FDB_PORTS[1], "MAC（56813 私有 FDB）"),
    ("arp", "1.3.6.1.2.1.4.22.1.2", "ARP"),
    ("port", "1.3.6.1.2.1.31.1.1.1.1", "接口名 ifName"),
    ("port", "1.3.6.1.2.1.2.2.1.8", "接口状态 ifOperStatus"),
    ("port", "1.3.6.1.2.1.17.7.1.4.5.1.1", "端口 PVID（Q-BRIDGE）"),
    ("lldp", "1.0.8802.1.1.2.1.4.1.1.4", "LLDP 邻居"),
]
DOT1D_TP_FDB = "1.3.6.1.2.1.17.4.3.1.2"      # BRIDGE 兜底列


async def walk(creds, base, timeout=30.0):
    t0 = time.perf_counter()
    try:
        rows, rep = await walk_column(creds, _userdata(creds), base,
                                      method=METHOD, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"base": base, "completed": False, "stop_reason": "exception",
                "error": f"{type(exc).__name__}: {exc}", "rows": 0, "pairs": []}
    return {"base": base, "completed": bool(rep["completed"]),
            "stop_reason": rep["stop_reason"], "error": rep["error"],
            "rows": len(rows), "seconds": round(time.perf_counter() - t0, 3),
            "pairs": [(o, v) for o, v in rows]}


async def getnext(creds, oid, timeout=10.0):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    engine = SnmpEngine()
    try:
        transport = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=4, retries=1)
        ei, es, _i, vbs = await asyncio.wait_for(
            next_cmd(engine, _userdata(creds), transport, ContextData(),
                     ObjectType(ObjectIdentity(oid))), timeout=timeout)
        if ei or es:
            return {"from": oid, "error": str(ei or es.prettyPrint())}
        return {"from": oid, "next_oid": str(vbs[0][0]) if vbs else None,
                "value": str(vbs[0][1]) if vbs else None}
    finally:
        engine.close_dispatcher()


def under(oid: str | None, prefix: str) -> str:
    if not oid:
        return "无返回"
    return f"仍在 {prefix} 内" if oid.startswith(prefix + ".") else "**已跳出该子树**"


async def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        creds = _probe_credentials(keys, sw)

    out: dict = {"switch_id": SWITCH_ID, "method": METHOD, "repeats": REPEATS}

    # ---- B4：两张标准 MAC 表的落点 ----
    print("=" * 70)
    print("B4 两张标准 MAC 表：0 行到底是「表存在但空」还是「表根本不存在」")
    print("=" * 70)
    landings = {}
    for label, base, tree in (
            ("Q-BRIDGE dot1qTpFdbPort", QBRIDGE_FDB_PORT, "1.3.6.1.2.1.17.7"),
            ("BRIDGE  dot1dTpFdbPort", DOT1D_TP_FDB, "1.3.6.1.2.1.17.4")):
        r = await getnext(creds, base)
        landings[label] = {**r, "verdict": under(r.get("next_oid"), tree)}
        print(f"  {label}")
        print(f"    从 {base} GETNEXT 一步 ->")
        print(f"    {r.get('next_oid') or r.get('error')}")
        print(f"    {landings[label]['verdict']}")
    w = await walk(creds, QBRIDGE_FDB_PORT)
    landings["Q-BRIDGE walk"] = {"rows": w["rows"], "completed": w["completed"],
                                 "stop_reason": w["stop_reason"]}
    print(f"  Q-BRIDGE walk 复核：{w['rows']} 行 completed={w['completed']}"
          f" {w['stop_reason']}")
    d = await walk(creds, DOT1D_TP_FDB)
    landings["BRIDGE walk"] = {"rows": d["rows"], "completed": d["completed"],
                               "stop_reason": d["stop_reason"]}
    print(f"  BRIDGE  walk 复核：{d['rows']} 行 completed={d['completed']}"
          f" {d['stop_reason']}")
    out["mac_table_landing"] = landings

    # ---- B1：20 轮，正确 6 列口径 ----
    print("\n" + "=" * 70)
    print(f"B1 20 轮 T_snmp（{METHOD.upper()}，{len(ROUND)} 列，§4.3.4 口径："
          f"snmp_l2mam 不读映射列）")
    print("=" * 70)
    secs, bad, rows_by_round = [], [], {}
    for i in range(REPEATS):
        t0 = time.perf_counter()
        incomplete, rb = [], {}
        for _cat, base, label in ROUND:
            r = await walk(creds, base)
            if not r["completed"]:
                incomplete.append(f"{label}:{r['stop_reason']}")
                continue
            rb[label] = r["rows"]
        sec = time.perf_counter() - t0
        if incomplete:
            bad.append({"round": i + 1, "seconds": round(sec, 3),
                        "incomplete": incomplete})
            print(f"  第 {i + 1:>2} 轮  {sec:6.2f}s  **作废** {incomplete}")
            continue
        secs.append(sec)
        rows_by_round[i + 1] = rb
        print(f"  第 {i + 1:>2} 轮  {sec:6.2f}s  {rb}")
    out["t_snmp"] = {"repeats": REPEATS, "method": METHOD,
                     "columns": [lbl for _c, _b, lbl in ROUND],
                     "valid_samples": len(secs), "rejected_rounds": bad,
                     "samples": [round(x, 3) for x in secs],
                     "rows_by_round": rows_by_round}
    if secs:
        ordered = sorted(secs)
        p95 = ordered[math.ceil(0.95 * len(ordered)) - 1]
        out["t_snmp"].update({"min": round(min(secs), 3),
                              "median": round(statistics.median(secs), 3),
                              "p95": round(p95, 3), "max": round(max(secs), 3),
                              "mean": round(statistics.fmean(secs), 3),
                              "stdev": round(statistics.stdev(secs), 3)
                              if len(secs) > 1 else 0.0})
        print(f"\n  有效 {len(secs)}/{REPEATS} 轮"
              f"   最小 {min(secs):.2f}s  中位 {statistics.median(secs):.2f}s"
              f"   **P95 {p95:.2f}s**  最大 {max(secs):.2f}s"
              f"  标准差 {statistics.stdev(secs):.3f}s")
        distinct = {json.dumps(v, sort_keys=True) for v in rows_by_round.values()}
        print(f"  每轮行数一致性：{'一致' if len(distinct) == 1 else '**有波动**'}"
              f"（{len(distinct)} 种组合，明细见 JSON）")

    (HERE / "b1_b4_retry.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细已落 {HERE.name}/b1_b4_retry.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
