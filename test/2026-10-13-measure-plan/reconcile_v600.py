"""V600 的 CLI 输出与同刻 SNMP 逐条对账。

锁定模板吃不下 V600（表头 4 行 + Age 列 + `Total items: N` 三处），但这不等于
这份输出不可信。**模板的问题是模板的问题，输出的可信度要单独验。**

所以这里自己按正则解析（不走模板），与 SNMP 的 hwdbDynFdbTable 对账：
  - MAC 集合交集
  - VLAN 分布逐条
  - 端口映射：CLI 给的是 10GE1/0/1 这种端口名，SNMP 给的是 ifIndex，
    要经 hwL2IfPortIfIndex 换算才能比。这一步同时验证那张表可用。

时间窗：MAC 老化 300 秒，两侧必须尽量同时取。CLI 与 SNMP 在同一轮里连着做。
"""

import asyncio
import json
import pathlib
import re
import sys
import time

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

# MAC VLAN/VSI/BD Learned-From Type [Age]
ROW = re.compile(
    r"^\s*([0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4})\s+"
    r"(\d+)/([^/\s]+)(?:/([^/\s]+))?\s+"
    r"(\S+)\s+(\S+)(?:\s+(\d+))?\s*$")


def parse_cli(path: pathlib.Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = ROW.match(line)
        if not m:
            continue
        # CLI 输出是 4 位一组、用横杠、**省略前导零**（2432-aee4-6a78）；
        # SNMP 解出来是小写冒号且补零（24:32:ae:e4:6a:78）。**不归一化就永远比不相交。**
        # 每组是 **4 位十六进制 = 2 个字节**，不是一个字节。
        # 2432-aee4-6a78 -> 24:32:ae:e4:6a:78
        mac = ":".join(
            b for g in m.group(1).split("-") for b in (g[0:2], g[2:4]))
        out.append({
            "mac": mac,
            "vlan": int(m.group(2)),
            "vsi": m.group(3),
            "bd": m.group(4) or "",
            "port_name": m.group(5),
            "type": m.group(6),
            "age": int(m.group(7)) if m.group(7) else None,
        })
    return out


async def walk(creds, base, cap=20000, method="next"):
    """method="bulk" 或 "next"。**标准 MIB 表必须用 next**——实测 V600 的
    ifName / ifDescr 用 GETBULK 走 0 行、GETNEXT 走 32 行，见 probe_bulk_vs_next.py。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, bulk_cmd, next_cmd,
    )
    engine = SnmpEngine()
    got = []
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


def decode_index(tail: str):
    # 段数随 VSI 名长度变（8 或 9），直接用产品自己的解码器，不在这里重写一份
    from netpulse.mac_probe import _decode_l2mam_index
    d = _decode_l2mam_index(tail)
    return (d[0], d[1]) if d else None


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == TARGET_ID)).one()
        creds = _probe_credentials(keys, sw)
        info = (sw.id, sw.name, sw.ip_address, sw.model, sw.mac_source)

    print(f"[{info[0]}] {info[1]}  {info[2]}  {info[3]}  路径={info[4]}")
    cli = parse_cli(HERE / "fdb_raw_display_v600_407.txt")
    print(f"\nCLI 侧（自己按正则解析，不走模板）：{len(cli)} 条")
    print(f"  MAC 唯一 {len({r['mac'] for r in cli})} 个")
    print(f"  VLAN 分布 {sorted({r['vlan'] for r in cli})}")
    print(f"  端口 {sorted({r['port_name'] for r in cli})}")
    print(f"  类型 {sorted({r['type'] for r in cli})}")
    print(f"  Age 范围 {min(r['age'] for r in cli if r['age'] is not None)}"
          f"–{max(r['age'] for r in cli if r['age'] is not None)} 秒")

    # SNMP 侧：紧接着取，缩小时间差
    t0 = time.time()
    raw = asyncio.run(walk(creds, L2MAM_DYN_FDB_PORT, method="bulk"))   # 私有表，BULK 可用
    ifn = asyncio.run(walk(creds, IFNAME, method="next"))            # 标准表，必须 GETNEXT
    snmp_secs = time.time() - t0
    names = {int(o.rsplit(".", 1)[1]): v for o, v in ifn}

    snmp = []
    for oid, val in raw:
        d = decode_index(oid[len(L2MAM_DYN_FDB_PORT) + 1:])
        if d:
            snmp.append({"mac": d[0], "vlan": d[1], "ifindex": int(val)})
    print(f"\nSNMP 侧（hwdbDynFdbPort 列 4）：{len(snmp)} 条，用时 {snmp_secs:.2f}s")
    print(f"  MAC 唯一 {len({r['mac'] for r in snmp})} 个")
    print(f"  VLAN 分布 {sorted({r['vlan'] for r in snmp})}")
    ifnames = {r['ifindex'] for r in snmp}
    port_by_if = {i: names.get(i, f"<ifName 未取到，ifIndex={i}>") for i in sorted(ifnames)}
    print(f"  ifName 表取到 {len(names)} 行，缺的 {sorted(ifnames - set(names))[:10]}")
    print(f"  端口（经 ifName 换算）：{port_by_if}")

    # ---- 对账 ----
    cli_m = {r["mac"] for r in cli}
    snmp_m = {r["mac"] for r in snmp}
    both = cli_m & snmp_m
    print(f"\n{'='*78}")
    print(f"MAC 集合：CLI {len(cli_m)}，SNMP {len(snmp_m)}，交集 {len(both)}")
    print(f"  一致率 {len(both) / max(len(cli_m), len(snmp_m), 1):.1%}")
    print(f"  只在 CLI：{sorted(cli_m - snmp_m)[:8]}")
    print(f"  只在 SNMP：{sorted(snmp_m - cli_m)[:8]}")

    c = {r["mac"]: r for r in cli}
    s_ = {r["mac"]: r for r in snmp}
    vlan_ok = sum(1 for m in both if c[m]["vlan"] == s_[m]["vlan"])
    print(f"\n交集内 VLAN 一致：{vlan_ok}/{len(both)}")

    port_ok = 0
    port_bad = []
    for m in both:
        want = c[m]["port_name"]
        got = names.get(s_[m]["ifindex"], "")
        if got == want:
            port_ok += 1
        else:
            port_bad.append((m, want, s_[m]["ifindex"], got))
    print(f"交集内端口名一致（CLI 端口名 vs SNMP ifIndex→ifName）：{port_ok}/{len(both)}")
    for m, want, idx, got in port_bad[:8]:
        print(f"   {m}  CLI「{want}」 SNMP ifIndex={idx} → ifName「{got}」")

    (HERE / "v600_reconcile.json").write_text(json.dumps(
        {"cli": len(cli), "snmp": len(snmp), "intersect": len(both),
         "vlan_match": vlan_ok, "port_match": port_ok,
         "cli_only": sorted(cli_m - snmp_m), "snmp_only": sorted(snmp_m - cli_m),
         "port_mismatch": port_bad[:20]}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n明细已落 v600_reconcile.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
