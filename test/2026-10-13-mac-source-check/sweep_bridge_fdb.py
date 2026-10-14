"""全网实测标准 BRIDGE-MIB `dot1dTpFdbPort`，用于推翻 V7 §4.3.1 的「全 N 台 0 行」。

**为什么必须全网扫**：V7 写的是「全 6 台 0 行」，后来 measure-plan 又是 8 台 0 行。
一个「所有样本都是 X」的结论只能用同等覆盖的反例去推翻——只测 4 台不足以支撑
「这个结论整体错了」。

**两段式，第一版写错了一次**：最初每台都把整列走完，而 400 行 = 400 个 GETNEXT
往返，75 台直接把 15 分钟的超时吃满、一条结果都没拿到。
**判「有没有行」一次 GETNEXT 就够**——「0 行」被任何一行推翻；
行数与完整性只在抽样设备上走到列尾再看。

**每台用它自己绑定的 `snmp_profile_id`。** 这不是形式主义：现场两档 v3 档案
（u1 / u2）**互斥**，`.26` 只认 u1、`.21` 只认 u2，用错档案那一次读数是空的，
当时差点把「脚本用错档案」写成「三台设备失联」。见 NOTES「那 3 台 S2700」。
"""

import asyncio
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: F401,E402
from netpulse.checks import BRIDGE_FDB_PORT, QBRIDGE_FDB_PORT  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

ROW_LIMIT = 4000
MAX_ATTEMPTS = 3
# 抽样走到列尾的台数——**行数与完整性只在这种规模上核**，不全网做。
SAMPLE_FULL = 6


async def _one(creds, base, timeout, retries):
    """一次 GETNEXT。返回 (状态, 行数)。

    状态三选一，**不许混为一谈**：
      row   —— 回的 OID 落在列里，**有行**
      end   —— 回的 OID 出了列，**设备响应了但这一列就是空的**
      net   —— 超时或报错，**没结论**（与「0 行」完全不同）
    把 net 当 end 读，就会把「不通」写成「设备没这张表」——这轮的错正是这么来的。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    from netpulse.mac_probe import _userdata

    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=timeout, retries=retries)
        try:
            ei, es, _, vbs = await asyncio.wait_for(
                next_cmd(engine, _userdata(creds), target, ContextData(),
                         ObjectType(ObjectIdentity(base))),
                timeout=timeout * 3)
        except asyncio.TimeoutError:
            return "net", 0
        if ei or es:
            return "net", 0
        return ("row" if str(vbs[0][0]).startswith(base + ".") else "end"), 0
    finally:
        engine.close_dispatcher()


async def walk_full(creds, base, timeout=4, retries=2):
    """走一列直到列尾。返回 (行数, 结束原因)。**只有 end 是完整结果。**"""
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

    with Session(engine) as s:
        profiles = {p.id: p for p in s.scalars(select(CredentialProfile).where(
            CredentialProfile.kind == "snmp", CredentialProfile.enabled == True))}
        rows = list(s.scalars(select(Switch).where(Switch.is_active == True)))

    print("在册 %d 台 —— 第一段：一次 GETNEXT 判有无行" % len(rows))
    print()

    stat = Counter()
    no_profile = []
    no_rows = []
    net_down = []
    has_rows = []

    for r in rows:
        prof = profiles.get(r.snmp_profile_id)
        if prof is None:
            stat["无SNMP档案"] += 1
            no_profile.append(r.ip_address)
            continue
        creds = _switch_probe_credentials(keys, r.ip_address, prof, None)
        state, _ = await _one(creds, BRIDGE_FDB_PORT, timeout=3, retries=1)
        stat[state] += 1
        if state == "row":
            has_rows.append(r.ip_address)
        elif state == "end":
            no_rows.append((r.ip_address, r.model))
        else:
            net_down.append(r.ip_address)

    print("=" * 74)
    print("标准 BRIDGE-MIB dot1dTpFdbPort = 1.3.6.1.2.1.17.4.3.1.2  全网实测")
    print("=" * 74)
    print("  有行 row  : %d 台" % stat["row"])
    print("  设备响应但该列空 end : %d 台" % stat["end"])
    print("  超时/报错 net（**没结论，不算 0 行**）: %d 台" % stat["net"])
    print("  无 SNMP 档案: %d 台" % stat["无SNMP档案"])
    if no_rows:
        print()
        print("  列为空的:")
        for ip, model in no_rows:
            print("    %-16s %s" % (ip, model))
    if net_down:
        print()
        print("  没读到（不参与结论）:", ", ".join(net_down))

    print()
    print("-" * 74)
    print("第二段：抽 %d 台走到列尾，核行数与完整性" % SAMPLE_FULL)
    print("-" * 74)
    shown = 0
    for r in rows:
        if shown >= SAMPLE_FULL:
            break
        if r.ip_address not in has_rows:
            continue
        prof = profiles.get(r.snmp_profile_id)
        creds = _switch_probe_credentials(keys, r.ip_address, prof, None)
        n, why = await walk_full(creds, BRIDGE_FDB_PORT)
        flag = "完整" if why == "end" else "**残表**"
        print("    %-16s %-24s %4d 行  %s" % (r.ip_address, r.model, n, why))
        shown += 1

    print()
    print("-" * 74)
    print("对照：Q-BRIDGE（V7 里唯一用原文真身复核过的「0 行」结论）抽检 12 台")
    print("-" * 74)
    q = Counter()
    for r in rows[:12]:
        prof = profiles.get(r.snmp_profile_id)
        if prof is None:
            continue
        creds = _switch_probe_credentials(keys, r.ip_address, prof, None)
        state, _ = await _one(creds, QBRIDGE_FDB_PORT, timeout=3, retries=1)
        q[state] += 1
    print("  row=%d  end=%d  net=%d" % (q["row"], q["end"], q["net"]))


if __name__ == "__main__":
    asyncio.run(main())
