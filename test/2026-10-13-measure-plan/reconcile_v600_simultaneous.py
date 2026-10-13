"""同刻对账：CLI 与 SNMP 尽量同时取，把时间差压到秒级并报出来。

上一版 CLI 是 09:35 抓的、SNMP 是 09:55 抓的，隔 20 分钟而 MAC 老化只有 300 秒，
拿 90.3% 当结论是不负责任的——NOTES §14.1 记过这个教训，这次不能重犯。

做法：先建 SSH 会话但不执行命令，**先取 SNMP**（快，1 秒内），紧接着立刻执行
`display mac-address`，然后比对，并把两侧的实际时间差打印出来。
时间差超过老化窗口的一半就明确标注「本次不可作数」。
"""

import asyncio
import json
import pathlib
import re
import sys
import time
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
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.checks import L2MAM_DYN_FDB_PORT  # noqa: E402

TARGET_ID = 407
IFNAME = "1.3.6.1.2.1.31.1.1.1.1"
ROW = re.compile(
    r"^\s*([0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4})\s+"
    r"(\d+)/([^/\s]+)(?:/([^/\s]+))?\s+(\S+)\s+(\S+)(?:\s+(\d+))?\s*$")
AGING_SEC = 300          # 现场实测的 MAC 老化
BANNER = ("Info: The max number of VTY users on line",
          "Info: The current login time is")


def norm(g: str) -> str:
    """CLI 的 4 位一组横杠、略前导零 -> 小写冒号补零。每组是 2 个字节。"""
    return ":".join(b for g2 in g.split("-") for b in (g2[0:2], g2[2:4]))


def parse_cli(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        m = ROW.match(line)
        if not m:
            continue
        if any(line.startswith(b.split(":")[0] + ":") for b in BANNER):
            continue
        out.append({"mac": norm(m.group(1)), "vlan": int(m.group(2)),
                    "port_name": m.group(5), "age": int(m.group(7)) if m.group(7) else None})
    return out


async def walk(creds, base, method, cap=20000):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd, next_cmd,
    )
    engine = SnmpEngine(); got = []
    try:
        target = await UdpTransportTarget.create((creds["ip_address"], 161), timeout=4, retries=1)
        cursor = base
        while len(got) < cap:
            try:
                if method == "bulk":
                    ei, es, _i, vbs = await asyncio.wait_for(
                        bulk_cmd(engine, _userdata(creds), target, ContextData(), 0, 64,
                                 ObjectType(ObjectIdentity(cursor)), lexicographicMode=False),
                        timeout=25)
                else:
                    ei, es, _i, vbs = await asyncio.wait_for(
                        next_cmd(engine, _userdata(creds), target, ContextData(),
                                 ObjectType(ObjectIdentity(cursor))), timeout=15)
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
        sw = s.scalars(select(Switch).where(Switch.id == TARGET_ID)).one()
        creds = _probe_credentials(keys, sw)

    from netmiko import ConnectHandler

    conn = ConnectHandler(device_type="huawei_vrp", host=creds["ip_address"], port=22,
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=20, timeout=60, fast_cli=False)
    try:
        # 先 SNMP（快），紧接着 CLI
        t_snmp0 = time.time()
        raw = asyncio.run(walk(creds, L2MAM_DYN_FDB_PORT, "bulk"))
        names_rows = asyncio.run(walk(creds, IFNAME, "next"))
        t_snmp1 = time.time()

        t_cli0 = time.time()
        raw_cli = conn.send_command("display mac-address", read_timeout=90)
        t_cli1 = time.time()
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass

    names = {int(o.rsplit(".", 1)[1]): v for o, v in names_rows}
    snmp = []
    for oid, val in raw:
        d = _decode(oid[len(L2MAM_DYN_FDB_PORT) + 1:])
        if d:
            snmp.append({"mac": d[0], "vlan": d[1], "ifindex": int(val)})
    cli = parse_cli(raw_cli)

    gap = max(abs(t_snmp1 - t_cli0), abs(t_cli1 - t_snmp0))
    print(f"SNMP 取数窗口 {t_snmp1 - t_snmp0:.2f}s（{datetime.fromtimestamp(t_snmp0):%H:%M:%S} → "
          f"{datetime.fromtimestamp(t_snmp1):%H:%M:%S}）")
    print(f"CLI  取数时刻  {datetime.fromtimestamp(t_cli1):%H:%M:%S}，耗时 {t_cli1 - t_cli0:.2f}s")
    print(f"**两侧最大时间差 {gap:.1f} 秒**（老化窗口 {AGING_SEC}s，"
          f"{'占 %.0f%%' % (gap / AGING_SEC * 100)}）")
    if gap > AGING_SEC / 2:
        print("  ⚠ 超过老化窗口的一半，本次结果只能作参考，不可作结论")

    c = {r["mac"]: r for r in cli}
    s_ = {r["mac"]: r for r in snmp}
    both = set(c) & set(s_)
    vlan_ok = sum(1 for m in both if c[m]["vlan"] == s_[m]["vlan"])
    port_ok = sum(1 for m in both
                  if names.get(s_[m]["ifindex"], "") == c[m]["port_name"])

    print(f"\nCLI {len(cli)} 条 / SNMP {len(snmp)} 条 / 交集 {len(both)}")
    print(f"MAC 一致率 {len(both) / max(len(c), len(s_), 1):.1%}")
    print(f"VLAN 一致 {vlan_ok}/{len(both)}")
    print(f"端口一致（CLI 端口名 vs SNMP ifIndex→ifName）{port_ok}/{len(both)}")
    print(f"只在 CLI {len(set(c) - set(s_))} 个，只在 SNMP {len(set(s_) - set(c))} 个")
    print(f"  CLI 独有 OUI：{sorted({m[:8] for m in set(c) - set(s_)})}")
    print(f"  SNMP 独有 OUI：{sorted({m[:8] for m in set(s_) - set(c)})}")
    # 按 (VLAN, 端口) 拆开看：整体差多少没意义，要看差在哪些格子
    from collections import Counter
    cc = Counter((r["vlan"], r["port_name"]) for r in cli)
    sc = Counter((r["vlan"], names.get(r["ifindex"], f"ifIndex {r['ifindex']}"))
                 for r in snmp)
    diff = [(k, cc.get(k, 0), sc.get(k, 0)) for k in sorted(set(cc) | set(sc))
            if cc.get(k, 0) != sc.get(k, 0)]
    print(f"\n按 (VLAN, 端口) 对比，只有 {len(diff)} 个格子不等（共 {len(cc | sc) if False else len(set(cc) | set(sc))} 格）：")
    for k, a, b in diff:
        print(f"   VLAN {k[0]:<5} {k[1]:<14} CLI {a:>4}  SNMP {b:>4}  差 {a - b:+d}")
    if not diff:
        print("   （无）")
    print(f"\nSNMP 独有 {len(set(s_) - set(c))} 个 —— 「SNMP ⊆ CLI」成立则应为 0")
    print(f"CLI 独有 {len(set(c) - set(s_))} 个")
    ages = [c[m]["age"] for m in set(c) - set(s_) if c[m]["age"] is not None]
    if ages:
        print(f"  CLI 独有条目的 Age：最小 {min(ages)}，最大 {max(ages)} 秒"
              f"（≤{gap:.0f}s 的说明是刚学的，落在时间差窗口里）")

    (HERE / "v600_reconcile.json").write_text(json.dumps(
        {"gap_sec": round(gap, 2), "cli": len(cli), "snmp": len(snmp),
         "intersect": len(both), "vlan_match": vlan_ok, "port_match": port_ok,
         "cli_only": sorted(set(c) - set(s_)), "snmp_only": sorted(set(s_) - set(c))},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n明细已落 v600_reconcile.json")
    return 0


def _decode(tail: str):
    from netpulse.mac_probe import _decode_l2mam_index
    return _decode_l2mam_index(tail)


if __name__ == "__main__":
    raise SystemExit(main())
