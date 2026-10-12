"""定点探测 HUAWEI-L2MAM-MIB（华为官方查 MAC 地址表用的 MIB）。

官方出处：S110/S110E/S210 V600R025C10 MIB Reference 的「MAC address table MIB」，
根对象 `1.3.6.1.4.1.2011.5.25.42.2`
= iso.org.dod.internet.private.enterprises.huawei(2011).huaweiMgmt(5)
  .hwDatacomm(25).hwL2Mgmt(42).hwL2MAM(2)

另有 EDOC1100129255《Querying Dynamic MAC Addresses on S Series Switches Through MIB》，
用 hwDynMacAddrQueryTable 按条件查动态 MAC。

这条路径如果通，FDB 就不用退回 CLI，`mac_source` 也不必分叉。
先看这几个根节点在不在 agent 树里。

纯只读 GETNEXT。
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, "D:/test/NetPulse/backend")

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402

CANDIDATES = [
    ("1.3.6.1.4.1.2011.5", "huaweiMgmt"),
    ("1.3.6.1.4.1.2011.5.25", "hwDatacomm"),
    ("1.3.6.1.4.1.2011.5.25.42", "hwL2Mgmt"),
    ("1.3.6.1.4.1.2011.5.25.42.2", "hwL2MAM  ← 官方 MAC 表 MIB 根"),
    ("1.3.6.1.4.1.2011.5.2", "设备上的 .5.2 是什么"),
    ("1.3.6.1.4.1.2011.6", "hwDev"),
    ("1.3.6.1.4.1.2011.2", "huaweiUtility"),
]


def load_device():
    keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
    pw = Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip()
    eng = make_engine(pw)
    with eng.connect() as conn:
        row = conn.execute(text(
            "SELECT p.snmp_v3_user, p.snmp_auth_key_encrypted, p.snmp_priv_key_encrypted, s.ip_address "
            "FROM switches s JOIN credential_profiles p ON p.id = s.snmp_profile_id "
            "WHERE s.is_active = 1 ORDER BY s.id LIMIT 1")).fetchone()
    return {"ip": row[3], "user": row[0],
            "auth_key": decrypt(keys, row[1]) if row[1] else None,
            "priv_key": decrypt(keys, row[2]) if row[2] else None}


async def main(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, next_cmd, usmAesCfb128Protocol,
        usmHMACSHAAuthProtocol,
    )

    creds = UsmUserData(device["user"],
                        authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
                        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol)
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=5, retries=0)
    ctx = ContextData()

    async def nxt(oid):
        try:
            errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
                next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=10)
        except asyncio.TimeoutError:
            return "[超时]"
        if errIndication or errStatus:
            return f"[{errIndication or errStatus}]"
        return str(varBinds[0][0])

    print("=== 候选根节点是否在 agent 树里 ===")
    for oid, name in CANDIDATES:
        got = await nxt(oid)
        inside = got.startswith(oid + ".")
        mark = "在" if inside else "不在"
        print(f"  [{mark}] {oid:<34} {name}")
        print(f"          -> {got}")

    print("\n=== 若 hwL2MAM 在，把它的子树走一遍 ===")
    base = "1.3.6.1.4.1.2011.5.25.42.2"
    if not (await nxt(base)).startswith(base + "."):
        print("  不在，跳过")
        engine.close_dispatcher()
        return

    cursor = base
    rows = []
    for _ in range(300):
        got = await nxt(cursor)
        if not got.startswith(base + "."):
            break
        rows.append(got)
        cursor = got
    print(f"  {len(rows)} 行：")
    for r in rows[:40]:
        print("   ", r)

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main(load_device()))