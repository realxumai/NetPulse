"""§15.7 ARP 的 VLAN context：找「同一个 MAC 出现在两个 VLAN」的样本。

规格要求的是「造两台 L3 同时拥有同一 MAC 的样本，确认按 §4.4 选中接入 VLAN 的
网关，而不是后写覆盖」。这里先只读扫描 8 台的 ARP 表，看现场**天然**有没有这种
MAC —— 有的话就不用造，没的话就得规划怎么造。
"""

import asyncio
import pathlib
import re
import sys
from collections import defaultdict

ROOT = pathlib.Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402

ARP = "1.3.6.1.2.1.4.22.1.2"
IFNAME = "1.3.6.1.2.1.31.1.1.1.1"          # ifName
PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"        # dot1qPvid
BRIDGE_PORT_IF = "1.3.6.1.2.1.17.1.1.0"    # dot1dBasePortIfIndex


async def walk(creds, base, cap=20000):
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


def norm_mac(b: bytes) -> str:
    return ":".join(f"{x:02x}" for x in b)


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        targets = [(int(x.id), x.name, x.model, x.mac_source, _probe_credentials(keys, x))
                   for x in s.scalars(select(Switch).where(Switch.is_active == 1)
                                      .order_by(Switch.id)).all()]

    async def one(creds):
        arp = await walk(creds, ARP)
        ifnames = await walk(creds, IFNAME)
        pvid = await walk(creds, PVID)
        bp = await walk(creds, BRIDGE_PORT_IF)
        names = {int(o.rsplit(".", 1)[1]): v for o, v in ifnames}
        pvids = {int(o.rsplit(".", 2)[1]): int(v) for o, v in pvid}
        bpmap = {int(o.rsplit(".", 1)[1]): int(v) for o, v in bp}
        raw = []
        for oid, val in arp:
            tail = oid[len(ARP) + 1:].split(".")
            raw.append({"br": int(tail[0]) if tail else -1,
                         "ip": ".".join(tail[1:]) if len(tail) == 5 else "",
                         "mac": norm_mac(val.encode("latin-1", "replace")[:6])})
        rows = [r for r in raw if r["ip"] and r["br"] in pvids]
        return rows, {"arp_raw": len(arp), "ifname": len(ifnames),
                      "pvid_rows": len(pvid), "bridgeport": len(bp),
                      "arp_index_ok": len(raw), "dropped_no_pvid": len(raw) - len(rows)}

    print(f"{'id':<5}{'型号':<20}{'ARP原始':>8}{'索引完整':>9}{'PVID行':>8}{'被丢':>6}"
          f"{'有效':>6}{'VLAN':>6}{'同MAC跨VLAN':>12}")
    print("-" * 92)
    dup_total = 0
    for sid, name, model, src, creds in targets:
        rows, dbg = asyncio.run(one(creds))
        by_mac = defaultdict(set)
        for r in rows:
            by_mac[r["mac"]].add(r["vlan"])
        dups = {m: v for m, v in by_mac.items() if len(v) > 1}
        vlans = sorted({r["vlan"] for r in rows})
        dup_total += len(dups)
        print(f"{sid:<5}{(model or '—'):<20}{dbg['arp_raw']:>8}{dbg['arp_index_ok']:>9}"
              f"{dbg['pvid_rows']:>8}{dbg['dropped_no_pvid']:>6}{len(rows):>6}"
              f"{len(vlans):>6}{len(dups):>12}   VLAN={vlans[:8]}")
        for m, v in list(dups.items())[:3]:
            detail = [(r["ip"], r["vlan"]) for r in rows if r["mac"] == m]
            print(f"       {m} 出现在 VLAN {sorted(v)}：{detail}")

    print()
    print(f"全网「同一 MAC 出现在多个 VLAN」的样本数：{dup_total}")
    if dup_total == 0:
        print("现场没有天然样本，§15.7 需要**人为制造**：")
        print("  办法 A：在同一台交换机上把一个终端 MAC 同时放进两个 VLAN 的 ARP 表")
        print("  办法 B：两台交换机给同一个 MAC 配同一 IP、不同 VLAN（最贴近规格原意）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
