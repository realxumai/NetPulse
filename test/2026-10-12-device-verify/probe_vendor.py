"""确认三台设备的真实厂商与固件版本。

背景：320 的 sysObjectID 企业号是 56813、sysDescr 里出现 "FutureMatrix"。
IANA 登记 56813 = DONGGUAN HUARONG COMMUNICATION TECHNOLOGIES CO.,LTD.
（东莞华荣通信技术），而 S5735S-S24T4X-XA 在渠道上挂的是「华为数通智选」，
同系列还有「华为坤灵 S5735S」——所以是华为自有品牌的智选产品线，不是锐捷。
（曾经误判成锐捷：PEN 对照表是凭印象填的，实际锐捷不是这个号。查证过程见 NOTES.md。）

另外确认三台的 FDB 是不是「不存在」而非「空」。

纯只读。
"""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, "D:/test/NetPulse/backend")

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from probe_all_switches import AUTH, PRIV, load_rows  # noqa: E402

# 企业号 -> 厂商，用来独立于 sysDescr 交叉验证
ENTERPRISES = {
    "2011": "华为 HUAWEI（含数通智选/坤灵）",
    "56813": "东莞华荣通信技术",
    "9": "Cisco",
    "232": "HP / Aruba",
    "25506": "H3C",
    "14988": "Hikvision",
}


def describe_sysobjectid(oid: str) -> str:
    parts = oid.split(".")
    if len(parts) >= 5 and parts[:4] == ["1", "3", "6", "1"]:
        pen = parts[4]
        return ENTERPRISES.get(pen, f"企业号 {pen}")
    return "非标准前缀"


async def probe(sw):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, get_cmd, next_cmd,
    )
    import pysnmp.hlapi.v3arch.asyncio as hl

    cred = sw["snmp"]
    creds = UsmUserData(
        cred["user"], authKey=cred["auth_key"] or "", privKey=cred["priv_key"] or "",
        authProtocol=getattr(hl, AUTH[cred["auth"]]),
        privProtocol=getattr(hl, PRIV[cred["priv"]]))
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((sw["ip"], 161), timeout=4, retries=1)
    ctx = ContextData()

    async def get(oid):
        ei, es, _i, vb = await asyncio.wait_for(
            get_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=10)
        if ei:
            return f"[{ei}]"
        if es:
            return f"[{es.prettyPrint()[:50]}]"
        return str(vb[0][1])

    async def nxt(oid):
        ei, es, _i, vb = await asyncio.wait_for(
            next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=8)
        if ei or es:
            return f"[{ei or es}]"
        return str(vb[0][0])

    out = {}
    out["sysDescr"] = await get("1.3.6.1.2.1.1.1.0")
    sys_oid = await get("1.3.6.1.2.1.1.2.0")
    out["sysObjectID"] = sys_oid
    out["vendor_from_pen"] = describe_sysobjectid(sys_oid) if not sys_oid.startswith("[") else sys_oid
    out["sysServices"] = await get("1.3.6.1.2.1.1.3.0")
    out["ifDescr_head"] = (await nxt("1.3.6.1.2.1.2.2.1.2"))
    # FDB 表根的相邻节点：跳过去 = 不存在，返回自身子树 = 有数据
    out["getnext_qbridge_fdb"] = await nxt("1.3.6.1.2.1.17.5.1.4")
    out["getnext_dot1d_fdb"] = await nxt("1.3.6.1.2.1.17.2.5.1.4")
    out["getnext_dot1d_baseport"] = await nxt("1.3.6.1.2.1.17.1.4")
    engine.close_dispatcher()
    return out


async def run():
    rows = load_rows()
    for sw in rows:
        print("=" * 74)
        print(f"[{sw['id']}] {sw['name']}  {sw['ip']}   (库里 vendor=huawei)")
        print("=" * 74)
        try:
            r = await probe(sw)
        except Exception as exc:
            print(f"  失败: {type(exc).__name__}: {exc}\n")
            continue
        print("--- sysDescr 全文 ---")
        for line in str(r["sysDescr"]).splitlines():
            if line.strip():
                print("   ", line.strip())
        print(f"\n  sysObjectID  {r['sysObjectID']}")
        print(f"  企业号对照    {r['vendor_from_pen']}")
        print(f"  sysServices  {r['sysServices']}")
        print(f"  首个 ifDescr  {r['ifDescr_head']}")
        print("\n--- FDB 表是否存在（GETNEXT 是否跳过）---")
        for k, label in (("getnext_qbridge_fdb", "dot1qTpFdbTable"),
                         ("getnext_dot1d_fdb", "dot1dTpFdbTable"),
                         ("getnext_dot1d_baseport", "dot1dBasePortTable (对照)")):
            v = r[k]
            skipped = not str(v).startswith(("1.3.6.1.2.1.17.5.1.4", "1.3.6.1.2.1.17.2.5.1.4", "1.3.6.1.2.1.17.1.4"))
            print(f"    {label:<28} -> {v}   {'【跳过=不存在】' if skipped else '【在】'}")
        print()


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    asyncio.run(run())