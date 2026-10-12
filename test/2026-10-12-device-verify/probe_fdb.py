"""区分 dot1qTpFdbPort 是「表空」还是「VACM 没放行」。

思路：用 GET 打几个定点实例，不 walk 整棵子树。
SNMPv3 下无权限的子树返回 noSuchObject / authorizationError，
表存在但没数据返回 noSuchInstance / noSuchName。两者可以分开。

纯只读 GET，不 walk、不 set。
"""

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.crypto import decrypt, load_keys  # noqa: E402
from sqlalchemy import text  # noqa: E402

Q = "1.3.6.1.2.1.17.5"   # Q-BRIDGE-MIB
D = "1.3.6.1.2.1.17.2"   # BRIDGE-MIB dot1d

PROBES = [
    ("对照：已知有数据的 VLAN 名", f"{Q}.7.1.4.3.1.1.1"),
    ("对照：已知有数据的 ifName", "1.3.6.1.2.1.31.1.1.1.1.5"),
    ("Q dot1qTpFdbAddress.1.0", f"{Q}.1.4.1.1.1.0"),
    ("Q dot1qTpFdbPort.1.0", f"{Q}.1.4.1.2.1.0"),
    ("Q dot1qTpFdbPort.1.100", f"{Q}.1.4.1.2.1.100"),
    ("Q dot1qTpFdbStatus.1.0", f"{Q}.1.4.1.3.1.0"),
    ("Q dot1qTpFdbLearning", f"{Q}.1.4.1.4"),
    ("Q dot1qTpFdbTable 顶列 dot1qFdbId", f"{Q}.1.4.2.1.1"),
    ("D dot1dTpFdbAddress.1.0", f"{D}.5.1.4.1.1.1.0"),
    ("D dot1dTpFdbPort.1.0", f"{D}.5.1.4.1.2.1.0"),
    ("D dot1dBasePortIfIndex.1", "1.3.6.1.2.1.17.1.4.1.1.2.1"),
    ("D dot1dBasePortIfIndex 顶列", "1.3.6.1.2.1.17.1.4.1.1.2"),
    ("对照：ARP 表存在", "1.3.6.1.2.1.4.22.1.2.1.1.0"),
]

PER_PROBE_TIMEOUT = 25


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
    return {
        "ip": row[5], "user": row[0], "auth": row[1],
        "auth_key": decrypt(keys, row[2]) if row[2] else None,
        "priv": row[3], "priv_key": decrypt(keys, row[4]) if row[4] else None,
    }


async def run(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, usmAesCfb128Protocol,
        usmHMACSHAAuthProtocol, get_cmd,
    )

    creds = UsmUserData(
        device["user"], authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol,
    )
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=4, retries=1)
    ctx = ContextData()

    for label, oid in PROBES:
        try:
            errIndication, errStatus, _idx, varBinds = await asyncio.wait_for(
                get_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))),
                timeout=PER_PROBE_TIMEOUT,
            )
        except asyncio.TimeoutError:
            print(f"{label:34} 超时（{PER_PROBE_TIMEOUT}s）")
            continue
        if errIndication:
            print(f"{label:34} 传输层: {str(errIndication)[:60]}")
            continue
        if errStatus:
            print(f"{label:34} 错误状态: {errStatus.prettyPrint()[:70]}")
            continue
        print(f"{label:34} {str(varBinds[0][1])[:90]}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(run(load_device()))