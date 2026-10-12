"""有上限的 getnext 序列，看 1.3.6.1.2.1.17 底下到底有没有数据。

不 walk 整棵子树——设备对没有数据的子树会反复重试，直接把上一版脚本拖死了。
改成手动 getnext，取到设定条数就停。

纯只读。
"""

import asyncio
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.crypto import decrypt, load_keys  # noqa: E402
from sqlalchemy import text  # noqa: E402

START = "1.3.6.1.2.1.17"
BUDGET = 160


def load_device():
    key = os.environ.get("APP_MASTER_KEY")
    if not key:
        key = (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()
    keys = load_keys(key)
    pw = os.environ.get("NETPULSE_PASSWORD") or (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    eng = make_engine(pw)
    with eng.connect() as conn:
        row = conn.execute(text(
            "SELECT p.snmp_v3_user, p.snmp_auth_protocol, p.snmp_auth_key_encrypted, "
            "p.snmp_priv_protocol, p.snmp_priv_key_encrypted, s.ip_address "
            "FROM switches s JOIN credential_profiles p ON p.id = s.snmp_profile_id "
            "WHERE s.is_active = 1 ORDER BY s.id LIMIT 1"
        )).fetchone()
    return {"ip": row[5], "user": row[0],
            "auth_key": decrypt(keys, row[2]) if row[2] else None,
            "priv_key": decrypt(keys, row[4]) if row[4] else None}


async def run(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, usmAesCfb128Protocol,
        usmHMACSHAAuthProtocol, next_cmd,
    )

    creds = UsmUserData(
        device["user"], authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol,
    )
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=3, retries=0)
    ctx = ContextData()

    cursor = START
    seen = []
    for i in range(BUDGET):
        try:
            errIndication, errStatus, _idx, varBinds = await asyncio.wait_for(
                next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))),
                timeout=8,
            )
        except asyncio.TimeoutError:
            print(f"[{i}] getnext 超时，停在 {cursor}")
            break
        if errIndication or errStatus:
            print(f"[{i}] 结束：{str(errIndication or errStatus.prettyPrint())[:60]}，游标 {cursor}")
            break
        oid = str(varBinds[0][0])
        if not oid.startswith("1.3.6.1.2.1.17"):
            print(f"[{i}] 走出 1.3.6.1.2.1.17 子树，游标 {oid}，停止")
            break
        seen.append(oid)
        cursor = oid

    engine.close_dispatcher()

    # 按叶子名归类，看 FDB 相关子树出现过没有
    buckets = Counter()
    for oid in seen:
        parts = oid.split(".")
        leaf = ".".join(parts[:11]) if len(parts) > 11 else oid
        buckets[leaf] += 1
    print()
    print(f"在 1.3.6.1.2.1.17 下取到 {len(seen)} 个 OID（上限 {BUDGET}）")
    print("按叶子分类：")
    for leaf, count in sorted(buckets.items()):
        mark = ""
        if "17.5.1.4" in leaf:
            mark = "   <== dot1qTpFdbTable"
        if "17.2.5.1.4" in leaf:
            mark = "   <== dot1dTpFdbTable"
        if "17.1.4.1.1" in leaf:
            mark = "   <== dot1dBasePortTable"
        print(f"   {leaf:34} x{count}{mark}")
    print()
    fdb = [o for o in seen if ".17.5.1.4." in o or ".17.2.5.1.4." in o]
    print(f"FDB 子树的 OID 数量: {len(fdb)}")


if __name__ == "__main__":
    asyncio.run(run(load_device()))