"""修好的 walk，并用它重做 V600 的同刻对账。

**原 walk 有两个 bug，加在一起把「192 行」造了出来，于是我误判成设备有覆盖缺口：**

  1. 用整包**最后一个** varbind 当下一包游标，没有先过滤出**请求的那一列**。
     华为这台 agent 的 GETBULK 第 4 包会从列 4 (`…3.1.4.…`) 跨到列 8 (`…3.1.8.…`)，
     末个 varbind 因此不在目标表里。
  2. 一旦末个不在目标前缀就**整个 break**，把同一包里剩下的 13 个目标列行一起丢掉。

正确算法（RFC 3416 的 walk 语义）：
  - 从响应里挑出**落在目标列**的 varbind
  - 用其中**最后一个**的 OID 作下一包游标
  - **只有整包一个目标列的 varbind 都没有**时才判定到头

这个模块以后就是产品侧取数要用的那一份，所以放在这里而不是散在各个探测脚本里。
"""

import asyncio
import pathlib
import re
import sys
import time
from collections import Counter
from datetime import datetime

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-13-measure-plan"
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata, _decode_l2mam_index  # noqa: E402
from netpulse.checks import L2MAM_DYN_FDB_PORT  # noqa: E402

IFNAME = "1.3.6.1.2.1.31.1.1.1.1"
AGING_SEC = 300
ROW = re.compile(
    r"^\s*([0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4})\s+"
    r"(\d+)/([^/\s]+)(?:/([^/\s]+))?\s+(\S+)\s+(\S+)(?:\s+(\d+))?\s*$")


async def walk(creds, base, method="bulk", cap=20000, reps=64):
    """按列走。返回值附带每包的统计，便于发现跨列响应。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd, next_cmd,
    )
    e = SnmpEngine()
    got = []
    crossed = 0          # 出现过跨列的包数
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=5, retries=1)
        cur = base
        while len(got) < cap:
            try:
                if method == "bulk":
                    ei, es, _i, vbs = await asyncio.wait_for(
                        bulk_cmd(e, _userdata(creds), t, ContextData(), 0, reps,
                                 ObjectType(ObjectIdentity(cur)), lexicographicMode=False),
                        timeout=25)
                else:
                    ei, es, _i, vbs = await asyncio.wait_for(
                        next_cmd(e, _userdata(creds), t, ContextData(),
                                 ObjectType(ObjectIdentity(cur))), timeout=15)
            except asyncio.TimeoutError:
                break
            if ei or es or not vbs:
                break
            inside = [(str(o), str(v)) for o, v in vbs if str(o).startswith(base + ".")]
            if len(inside) < len(vbs):
                crossed += 1
            if not inside:
                break
            got.extend(inside)
            cur = inside[-1][0]
        return got, crossed
    finally:
        e.close_dispatcher()


def norm(g):
    return ":".join(b for x in g.split("-") for b in (x[0:2], x[2:4]))


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == 407)).one()
        creds = _probe_credentials(keys, sw)

    from netmiko import ConnectHandler
    conn = ConnectHandler(device_type="huawei_vrp", host=creds["ip_address"], port=22,
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=20, timeout=60, fast_cli=False)
    try:
        t0 = time.time()
        bulk, crossed = asyncio.run(walk(creds, L2MAM_DYN_FDB_PORT, "bulk"))
        ifn, _ = asyncio.run(walk(creds, IFNAME, "next"))
        t1 = time.time()
        cli_raw = conn.send_command("display mac-address", read_timeout=90)
        t2 = time.time()
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass

    names = {int(o.rsplit(".", 1)[1]): v for o, v in ifn}
    snmp = []
    for oid, val in bulk:
        d = _decode_l2mam_index(oid[len(L2MAM_DYN_FDB_PORT) + 1:])
        if d:
            snmp.append({"mac": d[0], "vlan": d[1], "ifindex": int(val)})
    cli = []
    for line in cli_raw.splitlines():
        m = ROW.match(line)
        if m:
            cli.append({"mac": norm(m.group(1)), "vlan": int(m.group(2)),
                        "port": m.group(5)})

    gap = max(abs(t1 - t2), abs(t2 - t0))
    print(f"SNMP 窗口 {datetime.fromtimestamp(t0):%H:%M:%S} → {datetime.fromtimestamp(t1):%H:%M:%S}"
          f"（{t1-t0:.2f}s），GETBULK 遇到 {crossed} 个跨列响应")
    print(f"CLI  取于 {datetime.fromtimestamp(t2):%H:%M:%S}（{t2-t1:.2f}s）")
    print(f"**两侧最大时间差 {gap:.1f}s**，占老化窗口 {gap/AGING_SEC:.0%}"
          f"{'  ⚠ 超过一半，不可作数' if gap > AGING_SEC/2 else ''}")

    c = {r["mac"]: r for r in cli}
    s_ = {r["mac"]: r for r in snmp}
    both = set(c) & set(s_)
    vlan_ok = sum(1 for m in both if c[m]["vlan"] == s_[m]["vlan"])
    port_ok = sum(1 for m in both
                  if names.get(s_[m]["ifindex"], "") == c[m]["port"])

    print(f"\nCLI {len(cli)} / SNMP {len(snmp)} / 交集 {len(both)}")
    print(f"MAC 一致率 {len(both)/max(len(c), len(s_), 1):.1%}")
    print(f"VLAN 一致 {vlan_ok}/{len(both)}")
    print(f"端口一致 {port_ok}/{len(both)}")
    print(f"只在 SNMP {len(set(s_)-set(c))}，只在 CLI {len(set(c)-set(s_))}")

    cc = Counter((r["vlan"], r["port"]) for r in cli)
    sc = Counter((r["vlan"], names.get(r["ifindex"], f"ifIndex {r['ifindex']}")) for r in snmp)
    diff = [(k, cc.get(k, 0), sc.get(k, 0)) for k in sorted(set(cc) | set(sc))
            if cc.get(k, 0) != sc.get(k, 0)]
    print(f"\n按 (VLAN, 端口) 共 {len(set(cc) | set(sc))} 格，不等 {len(diff)} 格：")
    for k, a, b in diff:
        print(f"   VLAN {k[0]:<5} {k[1]:<14} CLI {a:>4}  SNMP {b:>4}  差 {a-b:+d}")
    if not diff:
        print("   （无，全部一致）")

    (HERE / "v600_reconcile_fixed.json").write_text(__import__("json").dumps(
        {"gap_sec": round(gap, 2), "cross_col_packets": crossed,
         "cli": len(cli), "snmp": len(snmp), "intersect": len(both),
         "vlan_match": vlan_ok, "port_match": port_ok,
         "snmp_only": sorted(set(s_) - set(c)), "cli_only": sorted(set(c) - set(s_)),
         "diff_cells": [[k[0], k[1], a, b] for k, a, b in diff]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n明细已落 v600_reconcile_fixed.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
