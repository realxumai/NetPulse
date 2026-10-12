"""探一下已登记的交换机：SNMPv3 是否真的能连上，以及型号落在哪个叶子上。

只读。GET sysDescr / sysObjectID，不做 walk，不碰任何配置。
输出里把真机 IP 换成占位符。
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


def password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def master_key() -> str:
    env = os.environ.get("APP_MASTER_KEY")
    if env:
        return env.strip()
    path = ROOT / "backend" / ".runtime" / "master.key"
    return path.read_text(encoding="ascii").strip()


def load_device():
    eng = make_engine(password())
    with eng.connect() as conn:
        row = conn.execute(text(
            'SELECT s.ip_address, s."model", p.snmp_version, p.snmp_v3_user, '
            "p.snmp_auth_protocol, p.snmp_auth_key_encrypted, "
            "p.snmp_priv_protocol, p.snmp_priv_key_encrypted "
            "FROM switches s JOIN credential_profiles p ON p.id = s.snmp_profile_id "
            "WHERE s.is_active = 1 ORDER BY s.id LIMIT 1"
        )).fetchone()
    if row is None:
        raise SystemExit("库里没有启用中的交换机")
    keys = load_keys(master_key())
    return {
        "ip": row[0],
        "model": row[1],
        "version": row[2],
        "user": row[3],
        "auth_protocol": row[4],
        "auth_key": decrypt(keys, row[5]) if row[5] else None,
        "priv_protocol": row[6],
        "priv_key": decrypt(keys, row[7]) if row[7] else None,
    }


async def probe(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        CommunityData,
        ContextData,
        ObjectIdentity,
        ObjectType,
        SnmpEngine,
        UdpTransportTarget,
        UsmUserData,
        get_cmd,
        usmHMAC128SHA224AuthProtocol,
        usmHMAC192SHA256AuthProtocol,
        usmHMAC256SHA384AuthProtocol,
        usmHMAC384SHA512AuthProtocol,
        usmHMACMD5AuthProtocol,
        usmHMACSHAAuthProtocol,
        usmAesCfb128Protocol,
        usmAesCfb192Protocol,
        usmAesCfb256Protocol,
        usmAesBlumenthalCfb192Protocol,
        usmAesBlumenthalCfb256Protocol,
        usmDESPrivProtocol,
        usm3DESEDEPrivProtocol,
    )

    auth_map = {
        "MD5": usmHMACMD5AuthProtocol,
        "SHA": usmHMACSHAAuthProtocol,
        "SHA-224": usmHMAC128SHA224AuthProtocol,
        "SHA-256": usmHMAC192SHA256AuthProtocol,
        "SHA-384": usmHMAC256SHA384AuthProtocol,
        "SHA-512": usmHMAC384SHA512AuthProtocol,
    }
    priv_map = {
        "DES": usmDESPrivProtocol,
        "3DES": usm3DESEDEPrivProtocol,
        "AES-128": usmAesCfb128Protocol,
        "AES-192": usmAesCfb192Protocol,
        "AES-256": usmAesCfb256Protocol,
        "AES-192-b": usmAesBlumenthalCfb192Protocol,
        "AES-256-b": usmAesBlumenthalCfb256Protocol,
    }

    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=3, retries=1)
    probes = [
        ("sysDescr.0", "1.3.6.1.2.1.1.1.0"),
        ("sysObjectID.0", "1.3.6.1.2.1.1.2.0"),
        ("sysUpTime.0", "1.3.6.1.2.1.1.3.0"),
    ]
    print(f"target  = <真机地址>  version={device['version']}  user={device['user']}")
    print(f"auth    = {device['auth_protocol']}   priv = {device['priv_protocol']}")

    attempts = [(device["auth_protocol"], device["priv_protocol"])]
    if device["priv_protocol"] in ("AES-192", "AES-256"):
        alt = "AES-192-b" if device["priv_protocol"] == "AES-192" else "AES-256-b"
        attempts.append((device["auth_protocol"], alt))

    for auth_name, priv_name in attempts:
        if auth_name not in auth_map or priv_name not in priv_map:
            print(f"  跳过 {auth_name}/{priv_name}：没有对应常量")
            continue
        creds = UsmUserData(
            device["user"],
            authKey=device["auth_key"] or "",
            privKey=device["priv_key"] or "",
            authProtocol=auth_map[auth_name],
            privProtocol=priv_map[priv_name],
        )
        label = f"{auth_name} / {priv_name}"
        try:
            errIndication, errStatus, _, varBinds = await get_cmd(
                engine,
                creds,
                target,
                ContextData(),
                *[ObjectType(ObjectIdentity(oid)) for _, oid in probes],
            )
        except Exception as exc:  # noqa: BLE001
            print(f"  [{label}] 异常 {exc.__class__.__name__}: {str(exc)[:90]}")
            continue
        if errIndication:
            print(f"  [{label}] 失败: {errIndication}")
            continue
        if errStatus:
            print(f"  [{label}] 失败: {errStatus.prettyPrint()}")
            continue
        print(f"  [{label}] 成功")
        for (name, _), varbind in zip(probes, varBinds):
            print(f"      {name:14} = {varbind.prettyPrint()[:110]}")
        engine.close_dispatcher()
        return 0
    engine.close_dispatcher()
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(probe(load_device())))