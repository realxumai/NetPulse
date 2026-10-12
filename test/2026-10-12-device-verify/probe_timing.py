"""用 getnext 复核几个关键计时。

起因：walk_cmd 的结果在 dot1dBasePortIfIndex 上给错了（说 0 行，getnext 看到 45 行），
所以 collect_snmp.py 里的耗时也不能直接采信。这里用同一种方法重测。

纯只读。
"""

import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.crypto import decrypt, load_keys  # noqa: E402
from sqlalchemy import text  # noqa: E402

TARGETS = [
    ("dot1qVlanStaticName", "1.3.6.1.2.1.17.7.1.4.3.1.1", 5000),
    ("dot1qVlanStaticEgressPort", "1.3.6.1.2.1.17.7.1.4.3.1.2", 5000),
    ("ifName", "1.3.6.1.2.1.31.1.1.1.1", 500),
    ("ipNetToMediaPhysAddress", "1.3.6.1.2.1.4.22.1.2", 500),
    ("dot1qTpFdbPort", "1.3.6.1.2.1.17.5.1.4.1.2", 500),
]
REPEATS = 2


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
        for attempt in range(REPEATS):
            cursor, count = start, 0
            begin = time.perf_counter()
            while count < budget:
                try:
                    errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
                        next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))),
                        timeout=8,
                    )
                except asyncio.TimeoutError:
                    print(f"  [{label}] 超时停在第 {count} 个")
                    break
                if errIndication or errStatus:
                    break
                oid = str(varBinds[0][0])
                if not oid.startswith(start):
                    break
                count += 1
                cursor = oid
            spent = round(time.perf_counter() - begin, 3)
            stopped = "走完子树" if count < budget else "触及预算上限"
            print(f"{label:28} 第{attempt + 1}次  OID={count:<6} 耗时={spent:>8.2f}s  {stopped}")
        print()

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(run(load_device()))