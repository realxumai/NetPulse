"""判定 `hwdbDynFdbTable` 那 17 条缺失：是 GETBULK 截断，还是表本身就没有。

已排除：隧道条目（0 命中）、桥域（0 命中）。17 条是普通的 VLAN 179 动态条目，
出现在总表 / dynamic interface 10GE 1/0/1 / dynamic vlan 179 三处。

剩下的候选：
  (a) GETBULK 在这张表上被截断 —— 今天已经在别的表上踩过 GETBULK 的坑，
      必须排除。而且 VLAN179/上联 这一格是 62 条，62 接近我请求的
      max_repetitions=64，**这个巧合必须验**。
  (b) 表本身按某种条件不含这些条目。

做法：同一张表分别用 GETBULK 与 GETNEXT 走完，按 (VLAN, ifIndex) 统计，
再看那 17 条在 GETNEXT 的结果里有没有。
"""

import asyncio
import json
import pathlib
import sys
from collections import Counter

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


async def walk(creds, base, method, cap=20000, reps=64):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd, next_cmd,
    )
    e = SnmpEngine(); got = []
    sizes = []
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=4, retries=1)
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
                sizes.append("timeout")
                break
            if ei or es or not vbs:
                sizes.append("end")
                break
            last = str(vbs[-1][0])
            if not last.startswith(base + "."):
                sizes.append("out-of-tree")
                break
            sizes.append(len(vbs))
            got.extend((str(o), str(v)) for o, v in vbs)
            cur = last
    finally:
        e.close_dispatcher()
    return got, sizes


def to_rows(raw):
    out = []
    for oid, val in raw:
        d = _decode_l2mam_index(oid[len(L2MAM_DYN_FDB_PORT) + 1:])
        if d:
            out.append({"mac": d[0], "vlan": d[1], "ifindex": int(val)})
    return out


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == 407)).one()
        creds = _probe_credentials(keys, sw)

    ifn, _ = asyncio.run(walk(creds, IFNAME, "next"))
    names = {int(o.rsplit(".", 1)[1]): v for o, v in ifn}

    lost = set(json.loads((HERE / "v600_reconcile.json").read_text(encoding="utf-8"))["cli_only"])

    results = {}
    for method in ("bulk", "next"):
        raw, sizes = asyncio.run(walk(creds, L2MAM_DYN_FDB_PORT, method))
        rows = to_rows(raw)
        results[method] = rows
        cnt = Counter((r["vlan"], r["ifindex"]) for r in rows)
        macs = {r["mac"] for r in rows}
        hit = lost & macs
        print(f"GET{method.upper():<5} 总行 {len(rows):>4}  唯一 MAC {len(macs):>4}  "
              f"请求 reps=64  每包 varbind {sizes[:6]}{'…' if len(sizes) > 6 else ''}  "
              f"末包 {sizes[-1]}  17 条命中 {len(hit)}")
        big = cnt.most_common(3)
        for (v, idx), n in big:
            print(f"         VLAN {v:<5} ifIndex {idx:<3} ({names.get(idx, '?'):<10}) {n} 条")

    b, n_ = results["bulk"], results["next"]
    bm = {r["mac"] for r in b}
    nm = {r["mac"] for r in n_}
    print()
    print(f"BULK 独有 {len(bm - nm)}，NEXT 独有 {len(nm - bm)}")
    print(f"17 条里：BULK 命中 {len(lost & bm)}，NEXT 命中 {len(lost & nm)}")
    if lost & nm:
        print("  -> 结论：**GETBULK 截断**。GETNEXT 能取到，GETBULK 取不到。")
    elif lost & bm:
        print("  -> 结论：GETBULK 能取到，之前那次是时间差造成的。")
    else:
        print("  -> 结论：两种方式都取不到，**表本身不含这些条目**。")

    (HERE / "v600_bulk_vs_next.json").write_text(json.dumps(
        {"bulk_rows": len(b), "next_rows": len(n_),
         "bulk_only": sorted(bm - nm), "next_only": sorted(nm - bm),
         "lost_in_bulk": sorted(lost & bm), "lost_in_next": sorted(lost & nm)},
        ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
