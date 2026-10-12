"""验证 HUAWEI-L2MAM-MIB 里那张表是不是这台设备真正的 FDB。

已经定位到 `1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4.*`，索引里带 6 字节 MAC。
但「索引里有 MAC」不等于「这就是可用的 MAC 地址表」——可能是配置表、静态表、
或者某种查询条件表。要判定的三件事：

  1. 这张表有多少行，是不是和 CLI 的 28 条量级吻合
  2. 取值列有没有 MAC、VLAN、端口，语义对不对
  3. MAC 集合与 `display mac-address` 的 28 条能不能对上

对账基准是 fdb_from_cli.json（上一轮用 paramiko 取的，只读）。
纯只读 GETNEXT / GET。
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


def mac_of(index_tail: str):
    """从索引尾部抠出 6 字节 MAC。

    MAC 在索引里是「6 个子标识符」，前面可能带若干个条件段。
    这里不猜位置，而是把所有可能的 6 连续段都列出来，由调用方核对。
    """
    parts = index_tail.split(".")
    out = []
    for i in range(len(parts) - 5):
        seg = parts[i:i + 6]
        if all(p.isdigit() and 0 <= int(p) <= 255 for p in seg):
            out.append(":".join(f"{int(p):02x}" for p in seg))
    return out


async def main(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, get_cmd, next_cmd,
        usmAesCfb128Protocol, usmHMACSHAAuthProtocol,
    )

    creds = UsmUserData(device["user"],
                        authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
                        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol)
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=5, retries=0)
    ctx = ContextData()

    # 1) 摸清 .1.3.1 这张表有几列、各有多少行
    print("=== 摸表结构 ===")
    for col in range(1, 9):
        col_base = f"{BASE}.1.3.1.{col}"
        cursor, rows = col_base, []
        for _ in range(4000):
            try:
                ei, es, _i, vb = await asyncio.wait_for(
                    next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=10)
            except asyncio.TimeoutError:
                break
            if ei or es:
                break
            oid = str(vb[0][0])
            if not oid.startswith(col_base + "."):
                break
            rows.append((oid, vb[0][1]))
            cursor = oid
        if rows:
            print(f"  列 {col}: {len(rows)} 行   首行 {rows[0][0][len(BASE) + 1:]}")

    # 2) 取前几条的取值，看语义
    print("\n=== 前 6 行的取值 ===")
    col_base = f"{BASE}.1.3.1.4"
    cursor, rows = col_base, []
    for _ in range(6):
        ei, es, _i, vb = await asyncio.wait_for(
            next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=10)
        if ei or es:
            break
        oid = str(vb[0][0])
        if not oid.startswith(col_base + "."):
            break
        rows.append((oid, vb[0][1]))
        cursor = oid

    for oid, value in rows:
        tail = oid[len(BASE) + 1:]
        cands = mac_of(tail)
        print(f"  {tail}")
        print(f"      值 = {value!r}")
        print(f"      索引里的 6 字节候选 = {cands}")

    # 3) 与 CLI 的 MAC 集合对账
    cli = json.loads((HERE / "fdb_from_cli.json").read_text(encoding="utf-8"))
    cli_macs = {e["mac"] for e in cli}
    cli_by_vlan = {}
    for e in cli:
        cli_by_vlan.setdefault(e["vlan"], set()).add(e["mac"])
    print(f"\n=== 对账：CLI 有 {len(cli_macs)} 个 MAC ===")
    print(f"  按 VLAN: " + ", ".join(f"{v}:{len(m)}" for v, m in sorted(cli_by_vlan.items())))

    # 把表里所有行取出来，收集 MAC
    print("\n=== 抓取全表并与 CLI 对账 ===")
    cursor, seen_macs, vlan_hint = col_base, {}, {}
    for _ in range(6000):
        try:
            ei, es, _i, vb = await asyncio.wait_for(
                next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=10)
        except asyncio.TimeoutError:
            break
        if ei or es:
            break
        oid = str(vb[0][0])
        if not oid.startswith(col_base + "."):
            break
        tail = oid[len(col_base) + 1:]
        for m in mac_of(tail):
            seen_macs.setdefault(m, tail)
        cursor = oid

    print(f"  表内索引出现的不同 6 字节组合: {len(seen_macs)}")
    hit = sorted(set(seen_macs) & cli_macs)
    miss = sorted(cli_macs - set(seen_macs))
    print(f"  与 CLI 交集: {len(hit)}")
    print(f"  CLI 有但表里没直接出现: {len(miss)}")
    if hit:
        print(f"    例: {hit[:6]}")
    if miss:
        print(f"    例: {miss[:6]}")

    (HERE / "l2mam_probe.json").write_text(json.dumps({
        "rows_with_index": len(seen_macs),
        "cli_macs": len(cli_macs),
        "intersection": len(hit),
        "samples": {m: seen_macs[m] for m in hit[:20]},
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main(load_device()))