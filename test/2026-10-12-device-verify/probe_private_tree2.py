"""走一遍华为私有子树，打出骨架，找 MAC 地址表相关的节点。

上一版 probe_private_tree.py 报「2011 子树 0 节点」是**代码 bug**：
它只统计深度 <= 2 的节点，而该子树实际深度到 12，于是全部被筛掉。
这一版按深度分别统计，并把骨架打出来。

纯只读 GETNEXT。
"""

import asyncio
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, "D:/test/NetPulse/backend")

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402

BASE = "1.3.6.1.4.1.2011"
BUDGET = 30000

KEYWORDS = ("mac", "fdb", "addr", "bridge", "vlan", "eth", "port", "l2")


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

    cursor = BASE
    depth_count = Counter()
    skeleton = Counter()
    total = 0
    for _ in range(BUDGET):
        try:
            errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
                next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=10)
        except asyncio.TimeoutError:
            break
        if errIndication or errStatus:
            print(f"[停止] {errIndication or errStatus}")
            break
        oid = str(varBinds[0][0])
        if not oid.startswith(BASE + "."):
            print(f"[走出子树] {oid}")
            break
        rest = oid[len(BASE) + 1:]
        parts = rest.split(".")
        depth_count[len(parts)] += 1
        skeleton[".".join(parts[:4])] += 1
        total += 1
        cursor = oid

    print(f"私有子树 {BASE} 共 {total} 个 varbind\n")
    print("按深度：")
    for d in sorted(depth_count):
        print(f"  深度 {d:>2}: {depth_count[d]} 行")
    print(f"\n骨架（取前 4 段）共 {len(skeleton)} 条：")
    for prefix, count in sorted(skeleton.items()):
        print(f"  {BASE}.{prefix:<24} {count}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main(load_device()))