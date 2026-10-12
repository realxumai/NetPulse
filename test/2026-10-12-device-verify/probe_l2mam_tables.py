"""在设备上枚举 hwL2MAMObjects 下的所有表，按行数排序，找动态 MAC 地址表。

为什么不能在设备上按 MIB 编号猜：Observium 的 HUAWEI-L2MAM-MIB 是 2021-11 版
（Last revised 5 Nov 2021），而设备是 V200R010（2016 年前后），同一张表在两版里
的编号未必一致。所以直接扫 .1.N.1.C（N=1..64，C=1..6），按行数排序。

判据：动态 MAC 表的行数应当接近 CLI 的 416 条，且索引里能找到 6 字节 MAC
（MAC 段的每个子标识符都在 0..255）。上一轮误把 hwL2ProtclTnlStatisticsTable
当成了 MAC 表，就是因为没做这个核对。

纯只读 GETNEXT。
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, "D:/test/NetPulse/backend")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402

# 真机地址不落盘（AGENTS.md）。本目录其余脚本统一走这个环境变量。
IP = os.environ["NP_SSH_HOST"]
BASE = "1.3.6.1.4.1.2011.5.25.42.2.1"
MAX_TABLES = 70
MAX_ROWS = 700


def creds():
    keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
    eng = make_engine(Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        w = s.query(Switch).filter(Switch.ip_address == IP).one()
        sp = s.get(CredentialProfile, w.snmp_profile_id)
        return (sp.snmp_v3_user, decrypt(keys, sp.snmp_auth_key_encrypted),
                decrypt(keys, sp.snmp_priv_key_encrypted),
                sp.snmp_auth_protocol, sp.snmp_priv_protocol)


def mac_windows(index_tail: str):
    """索引里所有 6 段连续的合法 MAC 候选。"""
    parts = index_tail.split(".")
    out = []
    for i in range(len(parts) - 5):
        seg = parts[i:i + 6]
        if all(x.isdigit() and 0 <= int(x) <= 255 for x in seg):
            out.append(":".join(f"{int(x):02x}" for x in seg))
    return out


async def main():
    import pysnmp.hlapi.v3arch.asyncio as hl
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, next_cmd,
    )
    AUTH = {"MD5": hl.usmHMACMD5AuthProtocol, "SHA": hl.usmHMACSHAAuthProtocol}
    PRIV = {"DES": hl.usmDESPrivProtocol, "3DES": hl.usm3DESEDEPrivProtocol,
            "AES-128": hl.usmAesCfb128Protocol, "AES-192": hl.usmAesCfb192Protocol,
            "AES-256": hl.usmAesCfb256Protocol}

    user, ak, pk, auth, priv = creds()
    cred = UsmUserData(user, authKey=ak, privKey=pk,
                       authProtocol=AUTH[auth], privProtocol=PRIV[priv])
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((IP, 161), timeout=5, retries=1)
    ctx = ContextData()

    async def nxt(oid):
        try:
            ei, es, _i, vb = await asyncio.wait_for(
                next_cmd(engine, cred, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=8)
        except asyncio.TimeoutError:
            return None
        if ei or es:
            return None
        return str(vb[0][0]), vb[0][1]

    found = []
    print(f"扫描 {BASE}.<N>.1.<C>，N=1..{MAX_TABLES}，C=1..6\n")
    for n in range(1, MAX_TABLES + 1):
        best = 0
        best_col = 0
        for col in range(1, 7):
            base = f"{BASE}.{n}.1.{col}"
            cursor, count, first = base, 0, None
            for _ in range(MAX_ROWS):
                r = await nxt(cursor)
                if r is None or not r[0].startswith(base + "."):
                    break
                if first is None:
                    first = r
                count += 1
                cursor = r[0]
            if count > best:
                best, best_col, first_row = count, col, first
        if best > 0:
            found.append((n, best_col, best, first_row))

    found.sort(key=lambda x: -x[2])
    print(f"共发现 {len(found)} 张有数据的表，按行数排序：\n")
    print(f"  {'表':<6} {'列':<4} {'行数':>7}")
    for n, col, count, _first in found:
        print(f"  .{n:<5} .{col:<3} {count:>7}")

    print("\n=== 行数接近 CLI FDB(416) 的表，逐个看索引里有没有 6 字节 MAC ===")
    from ntc_templates.parse import parse_output
    here = Path(__file__).resolve().parent
    text = (here / "fdb_raw_display.txt").read_text(encoding="utf-8")
    rows = parse_output(platform="huawei_vrp", command="display mac-address", data=text)
    cli_macs = {r["destination_address"].lower().replace("-", ":") for r in rows}
    print(f"（CLI FDB {len(cli_macs)} 条作为对照）\n")

    for n, col, count, first in found:
        if count < 50:
            continue
        base = f"{BASE}.{n}.1.{col}"
        cursor, hits, samples = base, 0, []
        for _ in range(MAX_ROWS):
            r = await nxt(cursor)
            if r is None or not r[0].startswith(base + "."):
                break
            tail = r[0][len(base) + 1:]
            for mac in mac_windows(tail):
                if mac in cli_macs:
                    hits += 1
                    if len(samples) < 3:
                        samples.append((mac, r[0], str(r[1])))
            cursor = r[0]
        print(f"  .{n}.1.{col}  {count} 行  命中 CLI MAC {hits} 条")
        for mac, oid, val in samples:
            print(f"      {mac}  值={val}")
            print(f"      {oid}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main())