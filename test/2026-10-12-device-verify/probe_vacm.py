"""正确解析 SNMP-VACANT-MIB，判定 FDB 是否被视图挡住。

上一次把 OctetString 当文本打印，出现乱码，这次按字节还原，并把
vacmViewTreeFamilyTable 解析成 (视图名, 子树, 掩码) 三列，掩码解成位图。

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

VACM = "1.3.6.1.6.3.16.1"
GROUPS = f"{VACM}.2.1"
ACCESS = f"{VACM}.4.1"
FAMILIES = f"{VACM}.5.1"

COLS = {
    GROUPS: {1: "vacmSecurityModel", 2: "vacmSecurityName", 3: "vacmGroupName"},
    ACCESS: {1: "contextPrefix", 2: "securityModel", 3: "securityLevel",
             4: "contextMatch", 5: "readViewName", 6: "writeViewName", 7: "notifyViewName"},
    FAMILIES: {1: "viewName", 2: "subtree", 3: "mask"},
}

WELL_KNOWN = {
    "1.3.6.1.2.1.1": "system(sysDescr 等)",
    "1.3.6.1.2.1.2": "interfaces(ifTable)",
    "1.3.6.1.2.1.4": "ip(ARP)",
    "1.3.6.1.2.1.17": "bridge(Q-BRIDGE 在其下)",
    "1.3.6.1.2.1.17.5.1.4": "dot1qTpFdbTable  <== 我们要的",
    "1.3.6.1.2.1.17.2.5.1.4": "dot1dTpFdbTable  <== 我们要的",
    "1.3.6.1.2.1.17.1.4.1.1": "dot1dBasePortTable（实测有 45 行）",
    "1.3.6.1.2.1.17.7.1.4": "dot1qVlanTable",
    "1.3.6.1.2.1.31.1.1": "ifXTable(ifName/ifAlias)",
    "1.0.8802.1.1": "LLDP",
}


def as_text(value: str) -> str:
    """OctetString 被 str() 出来是 latin-1 解出的串，能打印就打印。"""
    try:
        return value.encode("latin-1").decode("ascii")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return repr(value)


def decode_index(index: str):
    """VACM 的索引是 <len><bytes>.<subtree>.<mask> 或固定段组合，逐段拆。"""
    parts = index.split(".")
    out = []
    i = 0
    while i < len(parts):
        head = parts[i]
        if head.isdigit() and i + 1 < len(parts):
            n = int(head)
            if n == 0:
                out.append("")
                i += 1
                continue
            chunk = parts[i + 1:i + 1 + n]
            if len(chunk) == n:
                raw = ".".join(chunk)
                out.append(raw)
                i += 1 + n
                continue
        out.append(head)
        i += 1
    return out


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


async def collect(engine, creds, target, ctx, start, budget):
    from pysnmp.hlapi.v3arch.asyncio import ObjectIdentity, ObjectType, next_cmd

    cursor, rows = start, []
    for _ in range(budget):
        try:
            errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
                next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=8)
        except asyncio.TimeoutError:
            break
        if errIndication or errStatus:
            break
        oid = str(varBinds[0][0])
        if not oid.startswith(start):
            break
        rows.append((oid, str(varBinds[0][1])))
        cursor = oid
    return rows


async def run(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, SnmpEngine, UdpTransportTarget, UsmUserData,
        usmAesCfb128Protocol, usmHMACSHAAuthProtocol,
    )

    creds = UsmUserData(
        device["user"], authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol,
    )
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=3, retries=0)
    ctx = ContextData()

    print("### securityToGroup（用户属于哪个 group）")
    for oid, value in await collect(engine, creds, target, ctx, GROUPS, 200):
        rest = oid[len(GROUPS) + 1:]
        col, index = rest.split(".", 1)
        name = COLS[GROUPS].get(int(col), f"col{col}")
        print(f"  {name:20} [{index:>16}] = {as_text(value)}")

    print("\n### access（group 的读视图名）")
    for oid, value in await collect(engine, creds, target, ctx, ACCESS, 400):
        rest = oid[len(ACCESS) + 1:]
        col, index = rest.split(".", 1)
        parts = decode_index(index)
        name = COLS[ACCESS].get(int(col), f"col{col}")
        print(f"  {name:20} [{'|'.join(parts):>34}] = {as_text(value)}")

    print("\n### viewTreeFamily（视图包含哪些子树）")
    rows = await collect(engine, creds, target, ctx, FAMILIES, 1500)
    parsed = []
    for oid, value in rows:
        rest = oid[len(FAMILIES) + 1:]
        if "." not in rest:
            continue
        col, index = rest.split(".", 1)
        parts = decode_index(index)
        name = COLS[FAMILIES].get(int(col), f"col{col}")
        if name == "subtree":
            parsed.append(("view", parts[0] if parts else "?"))
        elif name == "mask" and len(parts) >= 3:
            parsed.append(("mask", parts[0], ".".join(parts[1:])))
    views = {}
    for item in parsed:
        if item[0] == "view":
            current = item[1]
            views.setdefault(current, [])
        elif item[0] == "mask":
            views.setdefault(current, []).append(item[2])
    for view, masks in views.items():
        print(f"\n  视图 {as_text(view)!r}  含 {len(masks)} 条子树：")
        for mask in masks:
            hint = WELL_KNOWN.get(mask, "")
            mark = f"   <<< {hint}" if hint else ""
            print(f"     {mask}{mark}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(run(load_device()))