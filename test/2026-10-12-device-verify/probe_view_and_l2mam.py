"""两件事。

一、视图掩码 F0 到底放行了什么（回答「是不是 snmp-agent 配置的问题」）
    实测 internet(1.3.6.1) 的每个子标识符能不能读到：
      1=directory 2=mgmt 3=experimental 4=private 10=transmission
    再实测 mgmt 之下 mib-2 的各个子树，特别是 bridge(17) 下的四张表。
    结论：哪一级开始被挡，就知道配置要不要改。

二、私有 MIB 的 MAC 表（我上一次的搜索方法可能是错的）
    上一次拿 28 条被截断的 CLI MAC 去搜索引，交集 0。但 `.1.3.1.4` 有 425 行，
    而 CLI 的 FDB 是 416 行——太接近了。这次拿**完整的 416 条**去对，
    并且把取值分布也统计出来：如果取值集中在某个 ifIndex（GE0/0/52 = 56），
    且比例接近 409/416，那它就是 MAC 地址表，只是我的索引切分方式不对。

纯只读。
"""

import asyncio
import os
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, "D:/test/NetPulse/backend")
sys.path.insert(0, str(HERE))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402

# 真机地址不落盘（AGENTS.md）。本目录其余脚本统一走这个环境变量。
IP = os.environ["NP_SSH_HOST"]
L2MAM = "1.3.6.1.4.1.2011.5.25.42.2"
TABLE = f"{L2MAM}.1.3.1.4"


def device():
    keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
    eng = make_engine(Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        w = s.query(Switch).filter(Switch.ip_address == IP).one()
        sp = s.get(CredentialProfile, w.snmp_profile_id)
        return (sp.snmp_v3_user, decrypt(keys, sp.snmp_auth_key_encrypted),
                decrypt(keys, sp.snmp_priv_key_encrypted),
                sp.snmp_auth_protocol, sp.snmp_priv_protocol)


def cli_macs():
    from ntc_templates.parse import parse_output
    text = (HERE / "fdb_raw_display.txt").read_text(encoding="utf-8")
    rows = parse_output(platform="huawei_vrp", command="display mac-address", data=text)
    macs, ports = {}, Counter()
    for r in rows:
        mac = r["destination_address"].lower().replace("-", ":")
        macs[mac] = r
        ports[r["destination_port"]] += 1
    return macs, ports


async def main():
    import pysnmp.hlapi.v3arch.asyncio as hl
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, next_cmd,
    )
    AUTH = {"MD5": hl.usmHMACMD5AuthProtocol, "SHA": hl.usmHMACSHAAuthProtocol}
    PRIV = {"DES": hl.usmDESPrivProtocol, "AES-128": hl.usmAesCfb128Protocol}

    user, ak, pk, auth, priv = device()
    creds = UsmUserData(user, authKey=ak, privKey=pk,
                        authProtocol=AUTH[auth], privProtocol=PRIV[priv])
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((IP, 161), timeout=5, retries=1)
    ctx = ContextData()

    async def nxt(oid):
        ei, es, _i, vb = await asyncio.wait_for(
            next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=10)
        if ei or es:
            return None
        return str(vb[0][0]), vb[0][1]

    # ---------- 一、视图边界 ----------
    print("=== 一、internet 各子标识符的可达性（掩码 F0 = 1111 0000）===")
    print("   internet = 1.3.6.1，子标识符 1=directory 2=mgmt 3=experimental 4=private 10=transmission\n")
    for num, name in ((1, "directory"), (2, "mgmt"), (3, "experimental"),
                      (4, "private"), (10, "transmission")):
        r = await nxt(f"1.3.6.1.{num}")
        if r is None:
            print(f"   1.3.6.1.{num:<3} {name:<14} [无响应]")
            continue
        oid = r[0]
        inside = oid.startswith(f"1.3.6.1.{num}.")
        print(f"   1.3.6.1.{num:<3} {name:<14} {'可达  ' if inside else '不可达'} -> {oid}")

    print("\n   mib-2(1.3.6.1.2.1) 下各子树：")
    for num, name in ((1, "system"), (2, "interfaces"), (4, "ip/ARP"),
                      (17, "bridge"), (31, "ifXTable"), (10, "snmpV2")):
        r = await nxt(f"1.3.6.1.2.1.{num}")
        oid = r[0] if r else "(无响应)"
        inside = bool(r) and oid.startswith(f"1.3.6.1.2.1.{num}.")
        print(f"   1.3.6.1.2.1.{num:<3} {name:<14} {'可达' if inside else '不可达'} -> {oid}")

    print("\n   bridge(1.3.6.1.2.1.17) 下各组：")
    for tail, label in (("1.4.1.1", "dot1dBasePortTable  对照，应有 52 行"),
                        ("2.5.1.4", "dot1dTpFdbTable     目标"),
                        ("5.1.4", "dot1qTpFdbTable     目标"),
                        ("7.1.4.3.1.1", "dot1qVlanStaticName 对照，应有数据"),
                        ("4.1.1", "dot1dStpPortTable   对照")):
        base = f"1.3.6.1.2.1.17.{tail}"
        r = await nxt(base)
        oid = r[0] if r else "(无响应)"
        inside = bool(r) and oid.startswith(base + ".")
        verdict = "子树存在" if inside else "子树不存在（被跳过）"
        print(f"   {base:<34} {verdict:<18} -> {oid}")

    # ---------- 二、私有 MIB 是不是 MAC 表 ----------
    print("\n=== 二、私有 MIB 表 vs CLI FDB ===")
    macs, cli_ports = cli_macs()
    print(f"   CLI FDB {len(macs)} 条，端口分布 {dict(cli_ports)}\n")

    cursor, rows = TABLE, []
    for _ in range(1000):
        r = await nxt(cursor)
        if r is None or not r[0].startswith(TABLE + "."):
            break
        rows.append((r[0], str(r[1])))
        cursor = r[0]
    print(f"   {TABLE} 共 {len(rows)} 行")

    vals = Counter(v for _o, v in rows)
    print(f"   取值分布（前 10）: {dict(vals.most_common(10))}")
    print(f"   不同取值个数: {len(vals)}")

    # 索引里逐个尝试 6 段连续窗口
    found = {}
    for oid, _v in rows:
        tail = oid[len(TABLE) + 1:].split(".")
        for i in range(len(tail) - 5):
            seg = tail[i:i + 6]
            if all(x.isdigit() and 0 <= int(x) <= 255 for x in seg):
                mac = ":".join(f"{int(x):02x}" for x in seg)
                if mac in macs:
                    found.setdefault(mac, oid)
    print(f"\n   6 段窗口命中 CLI MAC: {len(found)} 条")
    if found:
        print("   例：")
        for mac, oid in list(found.items())[:6]:
            print(f"     {mac}  ({macs[mac]['vlan_id']}/{macs[mac]['destination_port']})  <- {oid}")

    # 反向：把整行索引当成 MAC（有些实现把 MAC 直接放在索引尾部）
    print("\n   若索引本身不是 MAC，再看列 4 的取值是否等于 CLI 的端口分布：")
    cli_port_if = {"GE0/0/52": 56, "GE0/0/48": 52, "GE0/0/6": 10, "GE0/0/12": 14}
    print(f"   CLI 端口分布        {dict(cli_ports)}")
    print(f"   对应 ifIndex        {cli_port_if}")
    print(f"   SNMP 列 4 取值分布  {dict(vals.most_common(6))}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main())