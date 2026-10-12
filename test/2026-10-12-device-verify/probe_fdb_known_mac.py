"""定点 GET 已知存在的 MAC 在 FDB 表里的条目。

ARP 表里有 41 个 MAC，且都挂在 Vlanif241 / Vlanif300 上，说明这些 MAC
确实被这台交换机学习过。取其中几个，拼成 dot1qTpFdbPort 的索引直接 GET。

结果解读：
  返回端口号     -> FDB 表有数据，之前 0 行是采集方式的问题
  noSuchInstance -> 表存在但没有这个索引（表空）
  noSuchObject   -> 子树不在视图里，或 agent 没实现

纯只读 GET。
"""

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.crypto import decrypt, load_keys  # noqa: E402
from sqlalchemy import text  # noqa: E402

ifnames = {}


def to_hex(value: str) -> str:
    """把 latin-1 解出来的 6 字节串还原成十六进制 MAC。"""
    if len(value) == 6 and all(ord(c) < 256 for c in value):
        return ":".join(f"{b:02x}" for b in value.encode("latin-1"))
    return value.lower().replace(" ", "")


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


def known_macs():
    """从裁剪后的采集结果里取 ARP 的 MAC，配上它所在的 VLAN。"""
    data = json.loads((HERE / "snmp_raw_trimmed.json").read_text(encoding="utf-8"))
    pairs = []
    for oid, value in data["tables"]["ipNetToMediaPhysAddress"]["data"]:
        rest = oid[len("1.3.6.1.2.1.4.22.1.2."):]
        parts = rest.split(".")
        if len(parts) != 5:
            continue
        idx = int(parts[0])
        mac = to_hex(value.rsplit("=", 1)[-1].strip())
        vlan = 300 if idx == 58 else 241
        pairs.append((vlan, mac, parts[1:]))
    return pairs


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
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=3, retries=0)
    ctx = ContextData()

    pairs = known_macs()[:4]
    print(f"取 {len(pairs)} 个 ARP 里已学到的 MAC，定点 GET dot1qTpFdbPort\n")
    for vlan, mac, octets in pairs:
        suffix = ".".join(str(int(o)) for o in octets)
        oid = f"1.3.6.1.2.1.17.5.1.4.1.2.{vlan}.{suffix}"
        try:
            errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
                get_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=10)
        except asyncio.TimeoutError:
            print(f"  vlan {vlan} mac ...{mac[-5:]}  超时")
            continue
        if errIndication:
            print(f"  vlan {vlan} mac ...{mac[-5:]}  传输层 {str(errIndication)[:50]}")
            continue
        if errStatus:
            print(f"  vlan {vlan} mac ...{mac[-5:]}  {errStatus.prettyPrint()[:60]}")
            continue
        value = str(varBinds[0][1])
        print(f"  vlan {vlan} mac ...{mac[-5:]}  ->  {value!r}")

    print("\n对照：dot1dTpFdbPort（另一张 FDB 表）")
    for vlan, mac, octets in pairs[:2]:
        suffix = ".".join(str(int(o)) for o in octets)
        oid = f"1.3.6.1.2.1.17.2.5.1.4.1.2.{vlan}.{suffix}"
        errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
            get_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=10)
        print(f"  vlan {vlan}  ->  {str(varBinds[0][1])!r}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(run(load_device()))