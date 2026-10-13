"""按 (VLAN, 端口) 对比 CLI 与 SNMP，定位那 15 条的分布特征。

已知的：CLI 多出的 15 条全是 OUI fc:9f:fd、都在 VLAN 179、都在 10GE1/0/1、
Age 176–56268 秒（不是刚学的）。要回答的是「SNMP 在这一格到底有多少」，
以及「这一格是不是 SNMP 侧的容量上限或某种过滤」。
"""

import asyncio
import json
import pathlib
import re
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
ROW = re.compile(
    r"^\s*([0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4})\s+"
    r"(\d+)/([^/\s]+)(?:/([^/\s]+))?\s+(\S+)\s+(\S+)(?:\s+(\d+))?\s*$")


def norm(g):
    return ":".join(b for x in g.split("-") for b in (x[0:2], x[2:4]))


async def walk(creds, base, method, cap=20000):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd, next_cmd,
    )
    e = SnmpEngine(); got = []
    try:
        t = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=4, retries=1)
        cur = base
        while len(got) < cap:
            try:
                if method == "bulk":
                    ei, es, _i, vbs = await asyncio.wait_for(
                        bulk_cmd(e, _userdata(creds), t, ContextData(), 0, 64,
                                 ObjectType(ObjectIdentity(cur)), lexicographicMode=False), timeout=25)
                else:
                    ei, es, _i, vbs = await asyncio.wait_for(
                        next_cmd(e, _userdata(creds), t, ContextData(),
                                 ObjectType(ObjectIdentity(cur))), timeout=15)
            except asyncio.TimeoutError:
                break
            if ei or es or not vbs:
                break
            last = str(vbs[-1][0])
            if not last.startswith(base + "."):
                break
            got.extend((str(o), str(v)) for o, v in vbs)
            cur = last
    finally:
        e.close_dispatcher()
    return got


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == 407)).one()
        creds = _probe_credentials(keys, sw)

    cli_text = (HERE / "fdb_raw_display_v600_407.txt").read_text(encoding="utf-8")
    cli = []
    for line in cli_text.splitlines():
        m = ROW.match(line)
        if m:
            cli.append({"mac": norm(m.group(1)), "vlan": int(m.group(2)),
                        "port": m.group(5), "age": int(m.group(7)) if m.group(7) else None})

    raw = asyncio.run(walk(creds, L2MAM_DYN_FDB_PORT, "bulk"))
    ifn = asyncio.run(walk(creds, IFNAME, "next"))
    names = {int(o.rsplit(".", 1)[1]): v for o, v in ifn}

    snmp = []
    for oid, val in raw:
        d = _decode_l2mam_index(oid[len(L2MAM_DYN_FDB_PORT) + 1:])
        if d:
            idx = int(val)
            snmp.append({"mac": d[0], "vlan": d[1], "ifindex": idx,
                         "port": names.get(idx, f"ifIndex {idx}")})

    c_cnt = Counter((r["vlan"], r["port"]) for r in cli)
    s_cnt = Counter((r["vlan"], r["port"]) for r in snmp)
    print(f"{'VLAN':<7}{'端口':<14}{'CLI':>6}{'SNMP':>7}{'差':>6}")
    print("-" * 46)
    for key in sorted(set(c_cnt) | set(s_cnt)):
        c, sn = c_cnt.get(key, 0), s_cnt.get(key, 0)
        mark = "  <<<" if c != sn else ""
        print(f"{key[0]:<7}{key[1]:<14}{c:>6}{sn:>7}{c - sn:>+6}{mark}")
    print("-" * 46)
    print(f"{'合计':<21}{sum(c_cnt.values()):>6}{sum(s_cnt.values()):>7}"
          f"{sum(c_cnt.values()) - sum(s_cnt.values()):>+6}")

    cm = {r["mac"] for r in cli}
    sm = {r["mac"] for r in snmp}
    lost = cm - sm
    print(f"\nSNMP 侧缺的 {len(lost)} 个 MAC：")
    print(f"  OUI：{dict(Counter(m[:8] for m in lost))}")
    print(f"  (VLAN,端口)：{dict(Counter((r['vlan'], r['port']) for r in cli if r['mac'] in lost))}")
    print(f"  CLI 侧同 (VLAN,端口) 的总数："
          f"{dict(Counter((r['vlan'], r['port']) for r in cli))}")

    print("\nSNMP 侧在 VLAN179/10GE1/0/1 上有的 MAC 的 OUI：")
    got = [r["mac"] for r in snmp if r["vlan"] == 179 and r["port"] == "10GE1/0/1"]
    print(f"  {len(got)} 个，OUI 分布 {dict(Counter(m[:8] for m in got))}")
    print(f"\nSNMP 总行数 {len(snmp)}；若按桥端口分组，最大的组 "
          f"{max(s_cnt.values()) if s_cnt else 0} 行")

    (HERE / "v600_by_vlan_port.json").write_text(json.dumps(
        {"cli": {f"{k[0]}|{k[1]}": v for k, v in sorted(c_cnt.items())},
         "snmp": {f"{k[0]}|{k[1]}": v for k, v in sorted(s_cnt.items())},
         "lost_mac": sorted(lost)}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
