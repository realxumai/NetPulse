"""用有上限的 getnext 复核 FDB 子树。

起因：walk_cmd 对 dot1dBasePortIfIndex 返回 0 行，但同一台设备上
用 getnext 序列却看到该子树有 52 个 OID。两者矛盾，说明 walk 的结果不可信，
因此 dot1qTpFdbPort 的「0 行」也必须用同样的方法复核。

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

TARGETS = [
    ("dot1qTpFdbTable", "1.3.6.1.2.1.17.5.1.4", 3000),
    ("dot1dTpFdbTable", "1.3.6.1.2.1.17.2.5.1.4", 3000),
    ("dot1dBasePortTable", "1.3.6.1.2.1.17.1.4.1.1", 300),
]
PREFIX_LEN = {"dot1qTpFdbTable": len("1.3.6.1.2.1.17.5.1.4."),
              "dot1dTpFdbTable": len("1.3.6.1.2.1.17.2.5.1.4."),
              "dot1dBasePortTable": len("1.3.6.1.2.1.17.1.4.1.1.")}


def load_device():
    key = os.environ.get("APP_MASTER_KEY")
    if not key:
        key = (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()
    keys = load_keys(key)
    pw = os.environ.get("NETPULSE_PASSWORD") or (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    eng = make_engine(pw)
    with eng.connect() as conn:
        row = conn.execute(text(
            "SELECT p.snmp_v3_user, p.snmp_auth_key_encrypted, p.snmp_priv_key_encrypted, s.ip_address "
            "FROM switches s JOIN credential_profiles p ON p.id = s.snmp_profile_id "
            "WHERE s.is_active = 1 ORDER BY s.id LIMIT 1"
        )).fetchone()
    return {"ip": row[3], "user": row[0],
            "auth_key": decrypt(keys, row[1]) if row[1] else None,
            "priv_key": decrypt(keys, row[2]) if row[2] else None}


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

    for label, start, budget in TARGETS:
        cursor, count, columns = start, 0, Counter()
        samples = []
        for _ in range(budget):
            try:
                errIndication, errStatus, _idx, varBinds = await asyncio.wait_for(
                    next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))),
                    timeout=8,
                )
            except asyncio.TimeoutError:
                break
            if errIndication or errStatus:
                break
            oid = str(varBinds[0][0])
            if not oid.startswith(start):
                break
            count += 1
            tail = oid[PREFIX_LEN[label]:]
            columns[tail.split(".")[0]] += 1
            if len(samples) < 4:
                samples.append((tail, str(varbind_value(varBinds))))
            cursor = oid
        print(f"{label:20} OID 数={count:<6} 列分布={dict(columns)}")
        for tail, value in samples:
            print(f"      index {tail[:44]}  = {value[:50]}")
        print()

    engine.close_dispatcher()


def varbind_value(varBinds):
    return varBinds[0][1]


if __name__ == "__main__":
    asyncio.run(run(load_device()))