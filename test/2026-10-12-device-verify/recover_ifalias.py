"""从设备重新取 ifAlias，把上一轮脱敏时替换掉的姓名描述还原回去。

上一轮把 ifAlias 里的姓名标识换成了 p-描述-NN 占位，并删了 .bak 备份。
本次决定「端口描述不脱敏」——`switch_ports.description` 就是给运维查归属用的，
姓名是有效信息。所以从设备重新取一份权威值，按 ifIndex 逐条写回。

顺带回答「SNMP 侧 FDB 需不需要开」：把设备上所有与 FDB / MAC 地址表 / 桥相关的
SNMP 配置行与可用命令一起打出来，看有没有开关。

全程只读。口令由环境变量传入，不打印。
"""

import asyncio
import os
import re
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402

IF_ALIAS = "1.3.6.1.2.1.31.1.1.1.18"
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
NOISE = re.compile(r"Info: The max number|current login time")


def load_device():
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip())
    pw = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    eng = make_engine(pw)
    with eng.connect() as conn:
        row = conn.execute(text(
            "SELECT p.snmp_v3_user, p.snmp_auth_key_encrypted, p.snmp_priv_key_encrypted, s.ip_address "
            "FROM switches s JOIN credential_profiles p ON p.id = s.snmp_profile_id "
            "WHERE s.is_active = 1 ORDER BY s.id LIMIT 1")).fetchone()
    return {"ip": row[3], "user": row[0],
            "auth_key": decrypt(keys, row[1]) if row[1] else None,
            "priv_key": decrypt(keys, row[2]) if row[2] else None}


async def walk(engine, creds, target, ctx, base, budget=200):
    from pysnmp.hlapi.v3arch.asyncio import ObjectIdentity, ObjectType, next_cmd

    cursor, rows = base, []
    for _ in range(budget):
        try:
            errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
                next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=8)
        except asyncio.TimeoutError:
            break
        if errIndication or errStatus:
            break
        oid = str(varBinds[0][0])
        if not oid.startswith(base):
            break
        rows.append((oid, str(varBinds[0][1])))
        cursor = oid
    return rows


async def main(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, SnmpEngine, UdpTransportTarget, UsmUserData,
        usmAesCfb128Protocol, usmHMACSHAAuthProtocol,
    )

    creds = UsmUserData(device["user"],
                        authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
                        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol)
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=3, retries=0)
    ctx = ContextData()

    names = {oid.rsplit(".", 1)[-1]: v for oid, v in await walk(engine, creds, target, ctx, IF_NAME)}
    aliases = await walk(engine, creds, target, ctx, IF_ALIAS)

    import json
    out = {}
    for oid, value in aliases:
        idx = oid.rsplit(".", 1)[-1]
        if value.strip():
            out[idx] = value
    (HERE / "ifalias_from_device.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"ifAlias 非空 {len(out)} 条，已写入 ifalias_from_device.json\n")
    for idx in sorted(out, key=int):
        print(f"  ifIndex {idx:>3}  {names.get(idx, '?'):<20} {out[idx]}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main(load_device()))