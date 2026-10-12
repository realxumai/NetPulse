"""暴力定位 hwdbDynFdbTable 索引里 MAC 的位置，不再靠猜。

已知（MIB 原文）：
    HwdbDynFdbEntry ::= SEQUENCE {
        hwDynFdbMac     MacAddress,            -- 列 1，索引
        hwDynFdbVlanId  VlanIndex,             -- 列 2，索引
        hwDynFdbVsiName OCTET STRING,          -- 列 3，索引
        hwDynFdbPort    InterfaceIndexOrZero,  -- 列 4，实测值 56/52/10/16
        ... }
    hwdbDynFdbTable ::= { hwL2MAMObjects 3 }
    hwdbDynFdbEntry ::= { hwdbDynFdbEntry 1 }

SMIv2 索引里变长 OCTET STRING 编码成「长度 + 各字节」，所以 MacAddress 前面
会多一个长度子标识符，MAC 不一定从第 0 段开始。

办法：把整表取回来，对每个起始偏移 o（0..4）都算一遍「按 o 起取 6 段、
   不足 6 段则取到结尾」，统计有多少条能在 CLI FDB 的 416 条 MAC 里命中。
   命中最多、且数量接近行数的那组就是正确解码。

同时验证第 N 段是否为 VLAN（用 CLI 的 VLAN 集合比对）。
纯只读。
"""

import asyncio
import os
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, "D:/test/NetPulse/backend")

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402

# 真机地址不落盘（AGENTS.md）。本目录其余脚本统一走这个环境变量。
IP = os.environ["NP_SSH_HOST"]
ENTRY = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.1"   # hwdbDynFdbEntry
PORT_COL = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"  # hwDynFdbPort


def creds():
    keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
    eng = make_engine(Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        w = s.query(Switch).filter(Switch.ip_address == IP).one()
        sp = s.get(CredentialProfile, w.snmp_profile_id)
        return (sp.snmp_v3_user, decrypt(keys, sp.snmp_auth_key_encrypted),
                decrypt(keys, sp.snmp_priv_key_encrypted),
                sp.snmp_auth_protocol, sp.snmp_priv_protocol)


async def main():
    import pysnmp.hlapi.v3arch.asyncio as hl
    from ntc_templates.parse import parse_output
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, next_cmd,
    )
    AUTH = {"MD5": hl.usmHMACMD5AuthProtocol, "SHA": hl.usmHMACSHAAuthProtocol}
    PRIV = {"DES": hl.usmDESPrivProtocol, "AES-128": hl.usmAesCfb128Protocol}

    rows = parse_output(platform="huawei_vrp", command="display mac-address",
                        data=(HERE / "fdb_raw_display.txt").read_text(encoding="utf-8"))
    cli_macs = {r["destination_address"].lower().replace("-", ":") for r in rows}
    cli_vlans = Counter(int(r["vlan_id"]) for r in rows)
    print(f"CLI FDB: {len(cli_macs)} 个 MAC，VLAN 分布 {dict(cli_vlans)}\n")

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
        return str(vb[0][0]), str(vb[0][1])

    # 注意：第 1 列 hwDynFdbMac 是 not-accessible 的索引对象，agent 不供它，
    # 所以 .3.1.1 走 0 行是正常的。要从可访问的列（如第 4 列 hwDynFdbPort）反推索引。
    cursor, idxs = PORT_COL, []
    for _ in range(900):
        r = await nxt(cursor)
        if r is None or not r[0].startswith(PORT_COL + "."):
            break
        idxs.append(r[0][len(PORT_COL) + 1:])
        cursor = r[0]
    print(f"第 4 列（hwDynFdbPort）{len(idxs)} 行\n")
    if not idxs:
        print("该表没有数据行")
        engine.close_dispatcher()
        return

    lens = Counter(len(i.split(".")) for i in idxs)
    print(f"索引段数分布: {dict(sorted(lens.items()))}\n")

    print("按起始偏移试解（取 6 段）：")
    best = (0, -1)
    for off in range(0, 5):
        hits = 0
        for idx in idxs:
            p = idx.split(".")
            seg = p[off:off + 6]
            if len(seg) != 6 or not all(x.isdigit() and int(x) <= 255 for x in seg):
                continue
            if ":".join(f"{int(x):02x}" for x in seg) in cli_macs:
                hits += 1
        print(f"  偏移 {off}: 命中 {hits:>4} / {len(idxs)}")
        if hits > best[1]:
            best = (off, hits)

    print("\n按「段长自适应」再试一次（偏移 o，取 6 段或直到结尾）：")
    for off in range(0, 5):
        hits = 0
        for idx in idxs:
            p = idx.split(".")
            seg = p[off:off + 6]
            seg = [x for x in seg if x.isdigit() and int(x) <= 255]
            if len(seg) >= 5:
                seg = seg[:6]
                if ":".join(f"{int(x):02x}" for x in seg) in cli_macs:
                    hits += 1
        print(f"  偏移 {off}: 命中 {hits:>4} / {len(idxs)}")

    print(f"\n最佳偏移 = {best[0]}（命中 {best[1]}）")
    print("\n前 5 条原始索引 + 前 5 条端口取值：")
    cursor, shown = PORT_COL, []
    for _ in range(5):
        r = await nxt(cursor)
        if r is None or not r[0].startswith(PORT_COL + "."):
            break
        shown.append((r[0][len(PORT_COL) + 1:], r[1]))
        cursor = r[0]
    for idx in idxs[:5]:
        print(f"  索引 {idx}")
    for idx, val in shown:
        print(f"  端口 {idx:<40} = {val}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main())