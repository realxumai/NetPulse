"""排查：S5735S-L24P4S-A2 为什么 mac_source = cli。

**先查探针，再谈设备。** 这一条是 AGENTS.md 的 must：
「探针报的数字在归因到设备之前，先查探针」——本仓库已经因为跳过这一步
把探针的错当成设备的缺陷上报过四次。

要区分三种可能：
  A. 设备真的不提供那两张 FDB 表        -> 归因于设备
  B. 表在，但我们读的那一列 0 行         -> 用错列，必须换 MIB
  C. 读表的方式有问题（预算/重试/视图）  -> 归因于探针

所以**不只读我们平时读的那一列**，而是把整棵子树 walk 一遍，
看「表在不在」「表里有多少行」「我们读的那一列有没有行」。
这三件事分开，结论才站得住。
"""

import asyncio
import sys
from pathlib import Path

# 这个脚本放在 test/<日期-目录>/ 下，netpulse 在 ../../backend。
# parents[0]=本目录 parents[1]=test parents[2]=仓库根
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys

# 我们平时读的两张表（V7 §4.3.1）
# **从 checks 取，不要在这里手写数字。** 原先手写的是 `1.3.6.1.2.1.17.5.1.4.1.2`，
# 按 BRIDGE-MIB 原文 `.17.5` 是 dot1dStatic 不是 qBridgeMIB——错值会直接
# 得出「Q-BRIDGE 没有行」的结论，而这个结论一旦写进文档就很难再被推翻。
from netpulse.checks import BRIDGE_FDB_PORT, QBRIDGE_FDB_PORT as QBRIDGE_FDB
L2MAM_DYN_FDB_PORT = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"  # hwdbDynFdbPort
# 整张表（不只是我们读的那一列）
L2MAM_TABLE = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1"
L2MAM_OBJECTS = "1.3.6.1.4.1.2011.5.25.42.2.1"


async def count_subtree(creds, base, limit=400, timeout=3, retries=1):
    """从 base 往下 GETNEXT，统计有多少个 varbind 落在 base 之内。

    只统计**落在子树内**的 varbind —— 这是本脚本的全部意义：
    走完一棵子树可能几千个 varbind，我们要看的是「这张表有没有行」，
    不是「这棵树有多大」。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    from netpulse.mac_probe import _userdata

    engine = SnmpEngine()
    total, columns = 0, {}
    try:
        target = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=timeout, retries=retries)
        ctx = ContextData()
        creds_data = _userdata(creds)
        cursor = base
        for _ in range(limit):
            try:
                _ei, _es, _i, vbs = await asyncio.wait_for(
                    next_cmd(engine, creds_data, target, ctx,
                             ObjectType(ObjectIdentity(cursor))),
                    timeout=timeout * 3)
            except asyncio.TimeoutError:
                return total, columns, "timeout"
            if _ei or _es:
                return total, columns, "error"
            oid = str(vbs[0][0])
            if not oid.startswith(base + "."):
                return total, columns, "end"
            total += 1
            # 记下落在第几列：…1.3.<col>.<row>
            tail = oid[len(base) + 1:].split(".")
            if len(tail) >= 2:
                columns.setdefault(tail[0], 0)
                columns[tail[0]] += 1
            cursor = oid
        return total, columns, "cap"
    finally:
        engine.close_dispatcher()


async def probe_one(creds, label):
    print("=" * 70)
    print(label, creds["ip_address"])
    print("=" * 70)

    from netpulse.mac_probe import _read_identity, _has_rows, QBRIDGE_FDB, L2MAM_DYN_FDB_PORT

    ident = await _read_identity(creds)
    print("  sysName =", ident.get("sys_name"))
    print("  型号    =", ident.get("model"))
    print("  固件    =", ident.get("firmware"))
    print("  sysObjectID =", ident.get("vendor_oid"))

    # A/B：整棵私有子树有多少 varbind
    total, cols, why = await count_subtree(creds, L2MAM_OBJECTS, limit=400, timeout=3)
    print()
    print("  [私有子树 hwL2MAMObjects %s]" % L2MAM_OBJECTS)
    print("    varbind 总数 =", total, " 结束原因 =", why)
    if cols:
        print("    落在 hwbDynFdbTable 各列的分布 =", cols)

    # B：整张 hwdbDynFdbTable
    total2, cols2, why2 = await count_subtree(creds, L2MAM_TABLE, limit=400, timeout=3)
    print()
    print("  [hwdbDynFdbTable %s]" % L2MAM_TABLE)
    print("    varbind 总数 =", total2, " 结束原因 =", why2)
    if cols2:
        print("    按列分布 =", cols2)
        print("    >>> 我们读的第 4 列（hwDynFdbPort）行数 =", cols2.get("4", 0))

    # 我们平时用的两个判据
    q = await _has_rows(creds, QBRIDGE_FDB, timeout=4)
    l = await _has_rows(creds, L2MAM_DYN_FDB_PORT, timeout=4)
    print()
    print("  [我们平时用的判据]")
    print("    dot1qTpFdbPort      有行?", q)
    print("    hwdbDynFdbPort      有行?", l)
    print()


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

    engine = make_engine(pwd)
    with Session(engine) as s:
        snmp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.kind == "snmp", CredentialProfile.enabled == True)).first()
        ssh = s.scalars(select(CredentialProfile).where(
            CredentialProfile.kind == "ssh", CredentialProfile.enabled == True)).first()

        targets = []
        for ip in sys.argv[1:]:
            targets.append((ip, _switch_probe_credentials(keys, ip, snmp, ssh)))

    for ip, creds in targets:
        await probe_one(creds, "设备")


if __name__ == "__main__":
    asyncio.run(main())
