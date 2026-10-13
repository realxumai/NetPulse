"""重测 dot1qPvid 与 LLDP —— 每次 walk 单独一个 asyncio.run。

上一版把 4 次 walk 放在同一个 asyncio.run() 里，每次 walk 都新建 SnmpEngine
并在 finally 里 close_dispatcher()。PySNMP 的 asyncio 传输是挂在事件循环上的共享
dispatcher，**关掉之后同一循环里再新建引擎就废了**，于是第 2、3、4 次 walk 全部
返回 0 行。表现极具欺骗性：第一项有数据、后面全 0，很像「这些设备没实现这些表」。

证据：
  probe_qbridge_vlan.py（每次单独 asyncio.run）→ dot1qPvid 有行，111=321、406=1
  measure_getbulk.py（FDB + LLDP 同一 run）    → FDB 有数、LLDP 全 0（假）

结论：**每次 walk 单独起一个 asyncio.run()**。慢一点，但结论可信。
"""

import asyncio
import pathlib
import sys

ROOT = pathlib.Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402

PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"
LLDP = "1.0.8802.1.1.2.1.4.1.1"
ARP = "1.3.6.1.2.1.4.22.1.2"
SYSNAME_LOCAL = "1.3.6.1.2.1.1.5.0"


async def walk(creds, base, cap=6000):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd,
    )
    engine = SnmpEngine()
    got = []
    try:
        target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=4, retries=1)
        cursor = base
        while len(got) < cap:
            try:
                ei, es, _i, vbs = await asyncio.wait_for(
                    bulk_cmd(engine, _userdata(creds), target, ContextData(), 0, 64,
                             ObjectType(ObjectIdentity(cursor)), lexicographicMode=False),
                    timeout=25)
            except asyncio.TimeoutError:
                break
            if ei or es or not vbs:
                break
            last = str(vbs[-1][0])
            if not last.startswith(base + "."):
                break
            got.extend((str(o), str(v)) for o, v in vbs)
            cursor = last
    finally:
        engine.close_dispatcher()
    return got


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        targets = [(int(x.id), x.name, x.model or "—", _probe_credentials(keys, x))
                   for x in s.scalars(select(Switch).where(Switch.is_active == 1)
                                      .order_by(Switch.id)).all()]

    print(f"{'id':<5}{'型号':<20}{'本机sysName':<18}{'PVID行':>7}{'LLDP邻居':>9}{'ARP行':>7}{'ARP VLAN数':>11}")
    print("-" * 92)

    rows_out = []
    for sid, name, model, creds in targets:
        # 关键：每一次 walk 一个独立的 asyncio.run
        pv = asyncio.run(walk(creds, PVID))
        ll = asyncio.run(walk(creds, LLDP))
        ar = asyncio.run(walk(creds, ARP))
        sn = asyncio.run(walk(creds, SYSNAME_LOCAL, cap=1))

        pvids = {int(o.rsplit(".", 1)[1]): int(v) for o, v in pv if v.isdigit()}
        # ARP 的 VLAN 靠 dot1qPvid 判定（§4.4），索引是 <bridgePort>.<ip1..4>
        arp_vlans = set()
        for oid, _v in ar:
            tail = oid[len(ARP) + 1:].split(".")
            if len(tail) == 5 and int(tail[0]) in pvids:
                arp_vlans.add(pvids[int(tail[0])])
        sysname = sn[0][1] if sn else ""

        rows_out.append({"id": sid, "name": name, "model": model, "sysname": sysname,
                         "pvid_rows": len(pv), "lldp": len(ll), "arp": len(ar),
                         "arp_vlans": sorted(arp_vlans)})
        print(f"{sid:<5}{model:<20}{sysname[:16]:<18}{len(pv):>7}{len(ll):>9}"
              f"{len(ar):>7}{len(arp_vlans):>11}   {sorted(arp_vlans)[:8]}")

    print()
    with_ll = [r for r in rows_out if r["lldp"] > 0]
    print(f"有 LLDP 邻居的设备：{[r['id'] for r in with_ll] or '无'}")
    print("本机 sysName 与台账名称不一致的设备（§15.5 的样本）：")
    for r in rows_out:
        if r["sysname"] and r["sysname"] != r["name"]:
            print(f"   [{r['id']}] 台账「{r['name']}」 vs 设备 sysName「{r['sysname']}」")
    print()
    print("有 ARP 的设备：", [(r["id"], r["arp"], r["arp_vlans"]) for r in rows_out if r["arp"]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
