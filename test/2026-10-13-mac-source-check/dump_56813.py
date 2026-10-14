"""确认 56813 子树下那张 FDB 表的结构。

关键问题：
  1. `1.3.6.1.4.1.56813.5.25.42.2.1` 下到底有哪些表？
  2. `.3.1` 是不是 FDB 表？第几列是可读的、能给出 MAC 与端口的？
  3. 索引布局与华为那套（MAC6+VLAN+VSI名）**是否一致**？
     ——如果不一致就不能直接套用解码器，那是另一个坑。
  4. 行数与 CLI `display mac-address` 对得上吗？（同一时刻取，避免老化干扰）
"""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402

FMI = "1.3.6.1.4.1.56813.5.25.42.2.1"   # FutureMatrix 的 hwL2MAMObjects 等价位置
HW = "1.3.6.1.4.1.2011.5.25.42.2.1"    # 华为的，对照


async def walk(creds, base, limit=600, timeout=3, retries=0):
    """GETNEXT 走完 base 子树，返回 [(oid, value)]，只保留落在 base 内的。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    from netpulse.mac_probe import _userdata

    engine = SnmpEngine()
    out = []
    try:
        target = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=timeout, retries=retries)
        cursor = base
        for _ in range(limit):
            try:
                ei, es, _, vbs = await asyncio.wait_for(
                    next_cmd(engine, _userdata(creds), target, ContextData(),
                             ObjectType(ObjectIdentity(cursor))), timeout=timeout * 3)
            except asyncio.TimeoutError:
                return out, "timeout"
            if ei or es:
                return out, "error"
            oid = str(vbs[0][0])
            if not oid.startswith(base + "."):
                return out, "end"
            out.append((oid, str(vbs[0][1])))
            cursor = oid
        return out, "cap"
    finally:
        engine.close_dispatcher()


async def main():
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
    import netpulse.dm_dialect  # noqa: F401
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from netpulse.db import make_engine
    from netpulse.models import CredentialProfile
    from netpulse.services import _switch_probe_credentials

    ip = sys.argv[1] if len(sys.argv) > 1 else "192.127.241.51"
    engine = make_engine(pwd)
    with Session(engine) as s:
        snmp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.kind == "snmp", CredentialProfile.enabled == True)).first()
        creds = _switch_probe_credentials(keys, ip, snmp, None)

    rows, why = await walk(creds, FMI, limit=800)
    print("设备", ip)
    print("私有子树", FMI)
    print("varbind 数 =", len(rows), " 结束原因 =", why)
    print()

    # 按「表 -> 列」聚合
    tables = {}
    for oid, _v in rows:
        parts = oid[len(FMI) + 1:].split(".")
        if len(parts) >= 3:
            key = ".".join(parts[:2])       # <表号>.<条目号>
            col = parts[2]                   # 列
            tables.setdefault(key, {}).setdefault(col, 0)
            tables[key][col] += 1

    print("表与列的分布：")
    for key in sorted(tables):
        print("   %-10s 列 -> %s" % (key, dict(sorted(tables[key].items()))))

    # 逐条看最像 FDB 的那张表的索引形状
    print()
    print("索引形状样本（前 5 条，按表分组）：")
    for key in sorted(tables):
        print("  表 %s" % key)
        shown = 0
        for oid, val in rows:
            parts = oid[len(FMI) + 1:].split(".")
            if len(parts) >= 3 and ".".join(parts[:2]) == key and shown < 5:
                tail = ".".join(parts[3:])
                segs = tail.split(".") if tail else []
                print("     列%s 索引段数=%-3d 值=%-8s 索引=%s"
                      % (parts[2], len(segs), val, tail[:70]))
                shown += 1


if __name__ == "__main__":
    asyncio.run(main())
