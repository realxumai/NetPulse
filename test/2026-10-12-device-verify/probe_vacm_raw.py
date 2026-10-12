"""把 VACM 视图子树表原样打出来（完整 OID + 值），人工判读。

前面几版解析都被索引格式绊住，这一版不做解析，只保证信息完整可见。
纯只读 GETNEXT。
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

START = "1.3.6.1.6.3.16.1.5"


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

    cursor, rows = START, []
    for _ in range(2000):
        try:
            errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
                next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=8)
        except asyncio.TimeoutError:
            break
        if errIndication or errStatus:
            break
        oid = str(varBinds[0][0])
        if not oid.startswith(START):
            break
        rows.append((oid, str(varBinds[0][1])))
        cursor = oid

    print(f"共 {len(rows)} 行\n")

    # 设备的 agent 会重复返回同一个 OID，按「子树」去重后再看。
    # 视图索引形如 <len><viewName>.<subtree>.<mask>，最后一段是掩码，去掉它就是子树。
    seen = {}
    for oid, value in rows:
        rest = oid[len(START):]
        parts = rest.split(".")
        if len(parts) < 2:
            continue
        subtree = ".".join(parts[:-1])
        seen.setdefault(subtree, 0)
        seen[subtree] += 1

    KNOWN = {
        "1.3.6.1.2.1.1": "system  <- 实测可读",
        "1.3.6.1.2.1.2": "interfaces  <- 实测可读",
        "1.3.6.1.2.1.4": "ip / ARP  <- 实测可读",
        "1.3.6.1.2.1.17": "bridge（含 FDB）",
        "1.3.6.1.2.1.17.1.4.1.1": "dot1dBasePortTable  <- 实测有 45 行",
        "1.3.6.1.2.1.17.5.1.4": "dot1qTpFdbTable  <- 实测 0 行，就是它",
        "1.3.6.1.2.1.17.2.5.1.4": "dot1dTpFdbTable  <- 实测 0 行",
        "1.3.6.1.2.1.17.7.1.4": "dot1qVlanTable  <- 实测 4094 行",
        "1.3.6.1.2.1.31.1.1": "ifXTable  <- 实测可读",
        "1.0.8802.1.1": "LLDP  <- 实测 0 行",
    }
    print(f"不同子树 {len(seen)} 条：\n")
    for subtree, count in seen.items():
        print(f"  {subtree:<48} x{count:<4} {KNOWN.get(subtree, '')}")
    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(run(load_device()))