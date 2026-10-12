"""枚举 agent 在 Q-BRIDGE 子树（1.3.6.1.2.1.17）下实际提供哪些表。

视图掩码 F0 已证明 1.3.6.1.2.1 整棵树放行，但 FDB 两张表仍然 0 行。
那就直接看这张子树底下 agent 到底给了什么。

纯只读 GETNEXT，按表分组统计行数。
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

BRIDGE = "1.3.6.1.2.1.17"

NAMES = {
    "1.3.6.1.2.1.17.1.4.1.1": "dot1dBasePortTable（实测 45 行）",
    "1.3.6.1.2.1.17.1.3.1": "dot1dTpTable",
    "1.3.6.1.2.1.17.2.5.1.4": "dot1dTpFdbTable  <== 目标之一",
    "1.3.6.1.2.1.17.4.1.1": "dot1dStpPortTable",
    "1.3.6.1.2.1.17.5.1.4": "dot1qTpFdbTable  <== 目标之一",
    "1.3.6.1.2.1.17.7.1.4": "dot1qVlanTable（实测 4094 行）",
    "1.3.6.1.2.1.17.7.1.4.5": "dot1qPvidTable",
}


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


async def run(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, next_cmd, usmAesCfb128Protocol,
        usmHMACSHAAuthProtocol,
    )

    creds = UsmUserData(device["user"],
                        authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
                        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol)
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=3, retries=0)
    ctx = ContextData()

    # 按「表」聚合：取 OID 的前若干段作为表键
    cursor = BRIDGE
    tables = Counter()
    samples = {}
    total = 0
    for _ in range(6000):
        errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
            next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=8)
        if errIndication or errStatus:
            break
        oid = str(varBinds[0][0])
        if not oid.startswith(BRIDGE + "."):
            break
        parts = oid[len(BRIDGE) + 1:].split(".")
        # 表标识：去掉末尾的列号与实例，取剩余前缀
        key = ".".join(parts[:2])
        tables[key] += 1
        samples.setdefault(key, oid)
        total += 1
        cursor = oid

    print(f"Q-BRIDGE 子树共 {total} 个 varbind，按「.17.<a>.<b>」聚合：\n")
    for key, count in sorted(tables.items(), key=lambda kv: -kv[1]):
        full = f"{BRIDGE}.{key}"
        note = NAMES.get(full, "")
        print(f"  1.3.6.1.2.1.17.{key:<12} {count:>5} 行   {note}")
        print(f"      例: {samples[key]}")

    print("\n--- 逐个确认 FDB 两张表 ---")
    for base in ("1.3.6.1.2.1.17.5.1.4", "1.3.6.1.2.1.17.2.5.1.4"):
        errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
            next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(base))), timeout=8)
        got = str(varBinds[0][0]) if varBinds else "(空)"
        print(f"  从 {base} 做 GETNEXT -> {got}")
        if errIndication or errStatus:
            print(f"      {errIndication or errStatus}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(run(load_device()))