"""判定 hwdbDynFdbTable 到底是不是 CLI 的那张 FDB 表。

已确定：索引一律 9 段、端口值与 FDB 分布吻合。现在比 VLAN 分布——
VLAN 在第 7 段（偏移 6）。若 VLAN 分布与 CLI FDB 的 9 个 VLAN 逐一对应，
就证明这张表就是 FDB，那么 MAC 一定也在这 9 段里，只是解法还不对。

同时从 MIB 原文读 hwDynFdbMac 的 SYNTAX，确认 MacAddress 这个 TC 的实际编码。
纯只读。
"""

import asyncio
import os
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, "D:/test/NetPulse/backend")

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402

# 真机地址不落盘（AGENTS.md）。本目录其余脚本统一走这个环境变量。
IP = os.environ["NP_SSH_HOST"]
PORT_COL = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"
MIB = Path(r"D:\test\NetPulse\vendor\mibs\huawei\HUAWEI-L2MAM-MIB")


def read_mib():
    if not MIB.is_file():
        print("MIB 不在本地，跳过 SYNTAX 检查")
        return
    txt = MIB.read_text(encoding="utf-8", errors="replace")
    for name in ("hwDynFdbMac", "hwDynFdbVlanId", "hwDynFdbVsiName", "hwDynFdbPort"):
        m = re.search(name + r"\s+OBJECT-TYPE\s+(.{0,300})", txt, re.S)
        if m:
            body = " ".join(m.group(1).split())
            print(f"  {name:<20} {body[:150]}")
    m = re.search(r"\bMacAddress\s*::=\s*TEXTUAL-CONVENTION\s*(.{0,200})", txt, re.S)
    if m:
        print(f"\n  MacAddress TC: {' '.join(m.group(1).split())[:200]}")


def creds():
    keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
    eng = make_engine(Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        w = s.query(Switch).filter(Switch.ip_address == IP).one()
        sp = s.get(CredentialProfile, w.snmp_profile_id)
        return (sp.snmp_v3_user, decrypt(keys, sp.snmp_auth_key_encrypted),
                decrypt(keys, sp.snmp_priv_key_encrypted),
                sp.snmp_auth_protocol, sp.snmp_priv_protocol)


async def main():
    import pysnmp.hlapi.v3arch.asyncio as hl
    from ntc_templates.parse import parse_output
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, next_cmd,
    )
    AUTH = {"MD5": hl.usmHMACMD5AuthProtocol, "SHA": hl.usmHMACSHAAuthProtocol}
    PRIV = {"DES": hl.usmDESPrivProtocol, "AES-128": hl.usmAesCfb128Protocol}

    print("=== MIB 原文里的字段定义 ===")
    read_mib()

    rows = parse_output(platform="huawei_vrp", command="display mac-address",
                        data=(HERE / "fdb_raw_display.txt").read_text(encoding="utf-8"))
    cli_vlans = Counter(int(r["vlan_id"]) for r in rows)
    print(f"\n=== CLI FDB 的 VLAN 分布（{len(rows)} 条）===")
    print("  " + str(dict(sorted(cli_vlans.items()))))

    user, ak, pk, auth, priv = creds()
    cred = UsmUserData(user, authKey=ak, privKey=pk,
                       authProtocol=AUTH[auth], privProtocol=PRIV[priv])
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((IP, 161), timeout=5, retries=1)
    ctx = ContextData()

    async def nxt(oid):
        try:
            ei, es, _i, vb = await asyncio.wait_for(
                next_cmd(engine, cred, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=8)
        except asyncio.TimeoutError:
            return None
        if ei or es:
            return None
        return str(vb[0][0]), str(vb[0][1])

    cursor, idxs = PORT_COL, []
    while len(idxs) < 900:
        r = await nxt(cursor)
        if r is None or not r[0].startswith(PORT_COL + "."):
            break
        idxs.append(r[0][len(PORT_COL) + 1:])
        cursor = r[0]

    print(f"\n=== 设备 hwdbDynFdbTable（{len(idxs)} 行）第 7 段当 VLAN 读 ===")
    snmp_vlans = Counter()
    for idx in idxs:
        p = idx.split(".")
        if len(p) >= 7 and p[6].isdigit():
            snmp_vlans[int(p[6])] += 1
    print("  " + str(dict(sorted(snmp_vlans.items()))))

    print("\n=== 逐 VLAN 对比 ===")
    allv = sorted(set(cli_vlans) | set(snmp_vlans))
    print(f"  {'VLAN':>6} {'CLI':>6} {'SNMP':>6}")
    same = 0
    for v in allv:
        c, n = cli_vlans.get(v, 0), snmp_vlans.get(v, 0)
        mark = "" if c == n else "   <== 不一致"
        if c == n:
            same += 1
        print(f"  {v:>6} {c:>6} {n:>6}{mark}")
    print(f"\n  VLAN 完全一致的档数: {same}/{len(allv)}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main())