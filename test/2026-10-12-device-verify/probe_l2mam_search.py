"""在整棵 hwL2MAM 子树里搜 CLI 已知的 MAC，判定这张表到底存不存在。

CLI 已知（fdb_from_cli.json）：
  00b0:d0:53:84:4d  (VLAN 189, GE0/0/52)
  08:54:11:cd:c9:60 (VLAN 190, GE0/0/52)
  ...

MAC 在 OID 索引里是 6 个子标识符，按十进制：
  00b0:d0:53:84:4d -> 0.176.208.83.132
  08:54:11:cd:c9:60 -> 8.84.17.205.201.96

所以只要子树里出现这 6 段连续子标识符，就说明有这张表；出现不出来，
说明这个固件上根本没有可用的 MAC 表，后面就不用再试了。

纯只读 GETNEXT。
"""

import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, "D:/test/NetPulse/backend")

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402

BASE = "1.3.6.1.4.1.2011.5.25.42.2"
BUDGET = 40000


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


async def main(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, next_cmd, usmAesCfb128Protocol,
        usmHMACSHAAuthProtocol,
    )

    cli = json.loads((HERE / "fdb_from_cli.json").read_text(encoding="utf-8"))
    # 每个 MAC 转成「十进制点分」形式，作为子标识符序列
    targets = {}
    for e in cli:
        octets = [str(int(x, 16)) for x in e["mac"].split(":")]
        targets[".".join(octets)] = e

    creds = UsmUserData(device["user"],
                        authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
                        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol)
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=5, retries=0)
    ctx = ContextData()

    cursor = BASE
    hits = {}
    scanned = 0
    tables = {}
    for _ in range(BUDGET):
        try:
            ei, es, _i, vb = await asyncio.wait_for(
                next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=10)
        except asyncio.TimeoutError:
            print(f"[超时停止] 已扫 {scanned}")
            break
        if ei or es:
            print(f"[停止] {ei or es}  已扫 {scanned}")
            break
        oid = str(vb[0][0])
        if not oid.startswith(BASE + "."):
            print(f"[走完子树] 最后一个 {oid}，共扫 {scanned}")
            break
        scanned += 1
        parts = oid[len(BASE) + 1:].split(".")
        # 记表分布：<group>.<x>.<y>
        tables[".".join(parts[:3])] = tables.get(".".join(parts[:3]), 0) + 1
        # 找 6 段连续的 MAC 匹配
        window = ".".join(parts)
        for mac_seq, entry in targets.items():
            if mac_seq in window:
                hits.setdefault(mac_seq, []).append(oid)
        cursor = oid

    print(f"\n扫过 {scanned} 个 varbind")
    print(f"CLI 已知 MAC {len(targets)} 个，在子树索引里命中 {len(hits)} 个")
    if hits:
        for mac_seq, oids in list(hits.items())[:10]:
            print(f"  命中 {mac_seq}  ({targets[mac_seq]['mac']}, VLAN {targets[mac_seq]['vlan']})")
            for o in oids[:3]:
                print(f"      {o}")
    else:
        print("  一个都没命中")

    print(f"\n表分布（前 3 段）共 {len(tables)} 组：")
    for k in sorted(tables):
        print(f"  {BASE}.{k:<22} {tables[k]}")

    (HERE / "l2mam_scan.json").write_text(json.dumps({
        "scanned": scanned,
        "cli_macs": len(targets),
        "hits": {k: v[:5] for k, v in hits.items()},
        "tables": tables,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main(load_device()))