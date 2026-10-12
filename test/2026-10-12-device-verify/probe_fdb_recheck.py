"""用 CLI 取到的真实 FDB 条目，去定点 GET 两张 FDB 表。

上一轮拿 ARP 里的 MAC 查 VLAN 241/300 是无效的——那些是设备自身 SVI 的 MAC，
本来就不该出现在 FDB 里。FDB 里的 MAC 在 VLAN 189/190，学习自 GE0/0/52。

这一轮用正确的前提复核：
  返回端口号    -> SNMP 侧 FDB 读得到，之前 0 行是采集方式的问题
  noSuchInstance-> 表存在但没有这个索引
  无响应        -> 子树没放行或 agent 没实现

纯只读。
"""

import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "backend"))

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402

TP = "1.3.6.1.2.1.17.5.1.4.1.2"      # dot1qTpFdbPort
DD = "1.3.6.1.2.1.17.2.5.1.4.1.2"      # dot1dTpFdbPort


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


def oid_suffix(mac_hyphen: str) -> str:
    """MAC 各字节转成 OID 子标识符（十进制、无前导零）。

    不能直接写 '00b0'——OID 子标识符不允许前导零，PySNMP 解析时会报
    NoSuchObjectError，且 '00b0' 本身也不是合法写法。
    """
    return ".".join(str(int(part, 16)) for part in mac_hyphen.split("-"))


async def run(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, get_cmd, usmAesCfb128Protocol,
        usmHMACSHAAuthProtocol, next_cmd,
    )

    entries = json.loads((HERE / "fdb_from_cli.json").read_text(encoding="utf-8"))
    print(f"CLI 侧取到 {len(entries)} 条 FDB 条目，逐条定点 GET：\n")

    creds = UsmUserData(device["user"],
                        authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
                        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol)
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=3, retries=0)
    ctx = ContextData()

    hits = misses = errors = 0
    for entry in entries[:8]:
        suffix = oid_suffix(entry["mac_hyphen"])
        line = (f"  VLAN {entry['vlan']:<4} {entry['mac_hyphen']} "
                f"CLI 说在 {entry['port']:<12} SNMP dot1qTpFdbPort -> ")
        for label, base in (("TP", TP), ("DD", DD)):
            oid = f"{base}.{entry['vlan']}.{suffix}"
            errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
                get_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=10)
            if errIndication:
                line += f"{label}: 传输失败 "
                errors += 1
            elif errStatus:
                line += f"{label}: {errStatus.prettyPrint().split(':')[0].strip()} "
                misses += 1
            else:
                value = str(varBinds[0][1])
                line += f"{label}: {value!r} "
                if value.strip():
                    hits += 1
                else:
                    misses += 1
        print(line)

    print(f"\n合计：取到值 {hits} 次，空/不存在 {misses} 次，传输错误 {errors} 次")

    print("\n再复查：walk 一遍 dot1qTpFdbPort 与 dot1dTpFdbPort，看总行数")
    for label, base in (("dot1qTpFdbPort", "1.3.6.1.2.1.17.5.1.4"),
                        ("dot1dTpFdbPort", "1.3.6.1.2.1.17.2.5.1.4")):
        cursor, count = base, 0
        for _ in range(400):
            errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
                next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=8)
            if errIndication or errStatus:
                break
            oid = str(varBinds[0][0])
            if not oid.startswith(base):
                break
            count += 1
            cursor = oid
        print(f"  {label}: {count} 行")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(run(load_device()))