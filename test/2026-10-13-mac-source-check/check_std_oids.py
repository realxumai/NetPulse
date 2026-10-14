"""实测三个「标准 FDB 表」OID，确认代码里那一个到底对不对。

**为什么要单独测**：2026-10-13 发现 `mac_probe.QBRIDGE_FDB` 写的是
`1.3.6.1.2.1.17.5.1.4.1.2`，而按 `vendor/mibs/huawei` 原文：

    dot1dStatic OBJECT IDENTIFIER ::= { dot1dBridge 5 }   -> 1.3.6.1.2.1.17.5
    qBridgeMIB  = 1.3.6.1.2.1.17.7                        (resolve_oids.py 已核)

也就是说 **`.17.5` 是 dot1dStatic，不是 Q-BRIDGE**。代码里那一级走的是另一棵子树。

同时 V7 §4.3.1 表里 `dot1dTpFdbPort` 写成 `.4.3.1.1.2`，而原文是
`dot1dTpFdbPort ::= { dot1dTpFdbEntry 2 }` = `.4.3.1.2`——`.4.3.1.1` 是
`dot1dTpFdbAddress`（not-accessible），`.4.3.1.1.2` 这个 OID 根本不存在。

所以三个 OID 全部要实测，不能拿任一侧的说法当定论。
**判据：只有 walk 走到 `end` 的结果才算数**，残表不参与结论（V600 实测会丢包）。
"""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: F401,E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

# (名字, OID, 出处)
CANDIDATES = (
    ("QBRIDGE 代码现值", "1.3.6.1.2.1.17.5.1.4.1.2",
     "mac_probe.QBRIDGE_FDB，疑为 dot1dStatic 子树"),
    ("QBRIDGE 原文真身", "1.3.6.1.2.1.17.7.1.2.2.1.2",
     "Q-BRIDGE-MIB: qBridgeMIBObjects→dot1qTp→FdbTable→Entry→col2"),
    ("BRIDGE-MIB", "1.3.6.1.2.1.17.4.3.1.2",
     "BRIDGE-MIB: dot1dTp→FdbTable→Entry→col2 (V7 写成 .4.3.1.1.2)"),
    ("端口→ifIndex", "1.3.6.1.2.1.17.1.4.1.2",
     "BRIDGE-MIB dot1dBasePortIfIndex，BRIDGE 路径要用它做映射"),
    ("STP V7记的", "1.3.6.1.2.1.17.4.1.1",
     "V7 §4.3.1 记的 dot1dStpPortTable(.4.1.1)，疑为 dot1dTpPortTable"),
    ("STP 原文真身", "1.3.6.1.2.1.17.2.15.1.1",
     "BRIDGE-MIB: dot1dStp{dot1dBridge 2}→PortTable{15}→Entry→col1"),
)

# 每台用它自己绑定的档案——**用错档案会读不到，误判成设备问题**。
CASES = (
    ("192.127.241.26", 152, "华为2011 S5720"),
    ("192.127.241.21", 349, "华为2011 S2700"),
    ("192.127.241.12", 152, "智选56813 S5735S"),
    ("192.128.241.187", 152, "华为2011 YunShan V600"),
)

ROW_LIMIT = 4000


async def walk(creds, base, timeout=4, retries=2):
    """走一列直到列尾。返回 (行数, 结束原因)。**只有 end 才是完整结果。**"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    from netpulse.mac_probe import _userdata

    engine = SnmpEngine()
    count = 0
    cursor = base
    try:
        target = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=timeout, retries=retries)
        for _ in range(ROW_LIMIT):
            try:
                ei, es, _, vbs = await asyncio.wait_for(
                    next_cmd(engine, _userdata(creds), target, ContextData(),
                             ObjectType(ObjectIdentity(cursor))),
                    timeout=timeout * 3)
            except asyncio.TimeoutError:
                return count, "timeout"
            if ei or es:
                return count, "error"
            oid = str(vbs[0][0])
            if not oid.startswith(base + "."):
                return count, "end"
            count += 1
            cursor = oid
        return count, "cap"
    finally:
        engine.close_dispatcher()


async def main():
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(
        encoding="utf-8").strip()
    engine = make_engine(pwd)
    profiles = {}
    with Session(engine) as s:
        for p in s.scalars(select(CredentialProfile).where(
                CredentialProfile.kind == "snmp",
                CredentialProfile.enabled == True)):
            profiles[p.id] = p

    width = max(len(c[0]) for c in CANDIDATES)
    header = "  " + "设备".ljust(16) + "类型".ljust(16)
    for name, _, _ in CANDIDATES:
        header += name.ljust(14)
    print(header)
    print("  " + "-" * (len(header) - 2))

    for ip, prof_id, kind in CASES:
        creds = _switch_probe_credentials(keys, ip, profiles[prof_id], None)
        line = "  " + ip.ljust(16) + kind.ljust(16)
        for name, oid, _ in CANDIDATES:
            n, why = await walk(creds, oid)
            # 残表不算数：写成 0 行会把「走不完」误判成「设备没有」。
            mark = str(n) if why in ("end", "cap") else "%s!" % n
            if why == "end":
                mark += "*" if n else ""
            line += mark.ljust(14)
        print(line)

    print()
    print("  * = 走到列尾(end)，结果完整；带 ! = 残表(timeout/error)，**不能当 0 行看**")
    print()
    for name, oid, src in CANDIDATES:
        print("  %-16s %s\n      出处: %s" % (name, oid, src))


if __name__ == "__main__":
    asyncio.run(main())
