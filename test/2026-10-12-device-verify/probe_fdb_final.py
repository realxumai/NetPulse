"""同一时刻抓两侧，彻底排除 MAC 老化干扰，判定 hwdbDynFdbTable 能否替代 Q-BRIDGE。

前面的比对全部失败在同一个坑上：SNMP 侧和 CLI 侧的抓取相隔 40 多分钟，
而 MAC 老化是 300 秒，所以两次的 MAC 集合本来就不该相同。
这一版把两条抓取压在同一时间窗里做。

解码依据（MIB 原文，不再猜）：
    hwdbDynFdbTable ::= { hwL2MAMObjects 3 }      -> .1.3
    hwdbDynFdbEntry ::= { hwdbDynFdbTable 1 }      -> .1.3.1
    SEQUENCE { hwDynFdbMac MacAddress,     -- 索引，not-accessible
               hwDynFdbVlanId VlanIndex,    -- 索引
               hwDynFdbVsiName OCTET STRING,-- 索引
               hwDynFdbPort InterfaceIndexOrZero }
    实测索引恒为 9 段：[6 字节 MAC][VLAN][vsiLen][vsiChars]

对照两条：
    SNMP：walk .1.3.1.4（hwDynFdbPort），解出 MAC / VLAN / 端口
    CLI ：netmiko 跑 display mac-address，用锁定版 ntc-templates 解析
纯只读。
"""

import asyncio
import os
import json
import sys
import time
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
PORT_COL = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"

# 现场这台设备的端口名 -> ifIndex，取自 IF-MIB（注意 ifIndex 与端口号不是一回事：
# ifIndex 52 是 GE0/0/48，ifIndex 56 才是 GE0/0/52）
IFINDEX_BY_NAME = {
    "GE0/0/52": 56, "GE0/0/48": 52, "GE0/0/6": 10, "GE0/0/12": 16,
}


def creds():
    keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
    eng = make_engine(Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        w = s.query(Switch).filter(Switch.ip_address == IP).one()
        sp = s.get(CredentialProfile, w.snmp_profile_id)
        hp = s.get(CredentialProfile, w.ssh_profile_id)
        return {
            "v3": (sp.snmp_v3_user, decrypt(keys, sp.snmp_auth_key_encrypted),
                   decrypt(keys, sp.snmp_priv_key_encrypted),
                   sp.snmp_auth_protocol, sp.snmp_priv_protocol),
            "ssh": (w.ip_address, hp.ssh_port or 22, hp.ssh_username,
                    decrypt(keys, hp.ssh_password_encrypted)),
        }


async def snmp_side():
    import pysnmp.hlapi.v3arch.asyncio as hl
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, next_cmd,
    )
    AUTH = {"MD5": hl.usmHMACMD5AuthProtocol, "SHA": hl.usmHMACSHAAuthProtocol}
    PRIV = {"DES": hl.usmDESPrivProtocol, "3DES": hl.usm3DESEDEPrivProtocol,
            "AES-128": hl.usmAesCfb128Protocol}
    user, ak, pk, auth, priv = creds()["v3"]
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

    cursor, out = PORT_COL, {}
    while len(out) < 2000:
        r = await nxt(cursor)
        if r is None or not r[0].startswith(PORT_COL + "."):
            break
        idx = r[0][len(PORT_COL) + 1:].split(".")
        if len(idx) == 9:
            mac = ":".join(f"{int(x):02x}" for x in idx[0:6])
            out[mac] = {"vlan": int(idx[6]), "port": int(r[1]), "index": ".".join(idx)}
        cursor = r[0]
    engine.close_dispatcher()
    return out


def cli_side():
    from netmiko import ConnectHandler
    from ntc_templates.parse import parse_output

    host, port, user, pw = creds()["ssh"]

    def go():
        return ConnectHandler(device_type="huawei_vrp", host=host, port=port,
                              username=user, password=pw,
                              conn_timeout=15, timeout=30, fast_cli=False)

    conn = go()
    try:
        text = conn.send_command("display mac-address", read_timeout=40)
    finally:
        conn.disconnect()
    lines = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("Info: The max number of VTY") or s.startswith("of current VTY") \
                or s.startswith("The current login time is"):
            continue
        lines.append(ln)
    clean = "\n".join(lines)
    while clean and not clean.splitlines()[0].strip():
        clean = "\n".join(clean.splitlines()[1:])
    rows = parse_output(platform="huawei_vrp", command="display mac-address", data=clean)
    # 模板输出的 MAC 是「000d-810d-19b4」这种不带前导零的写法，
    # SNMP 侧解出来是「00:0d:81:0d:19:b4」。两侧都必须按 2 位补零才能比。
    # 之前对不上就是这个原因——被误判成「表不对」。
    def pad(m):
        parts = m.lower().replace("-", "").replace(":", "").split()
        raw = m.lower().replace("-", "").replace(":", "")
        if len(raw) != 12:
            return None
        return ":".join(raw[i:i + 2] for i in range(0, 12, 2))

    return {pad(r["destination_address"]): r for r in rows if pad(r["destination_address"])}, clean


async def main():
    print("两侧同一时刻抓取（先 SNMP 后 CLI，间隔控制在老化周期内）…\n")
    t0 = time.time()
    snmp = await snmp_side()
    t1 = time.time()
    cli, raw = cli_side()
    t2 = time.time()
    print(f"  SNMP 抓取 {len(snmp)} 条，用时 {t1-t0:.1f}s")
    print(f"  CLI  抓取 {len(cli)} 条，用时 {t2-t1:.1f}s")
    print(f"  两条抓取相隔 {t2-t1:.1f} 秒（MAC 老化 300 秒）\n")

    (HERE / "fdb_snmp_now.json").write_text(
        json.dumps(snmp, ensure_ascii=False, indent=2), encoding="utf-8")
    (HERE / "fdb_cli_now.txt").write_text(raw, encoding="utf-8")

    both = set(snmp) & set(cli)
    only_snmp = set(snmp) - set(cli)
    only_cli = set(cli) - set(snmp)
    print(f"=== MAC 集合比对 ===")
    print(f"  SNMP          {len(snmp)}")
    print(f"  CLI           {len(cli)}")
    print(f"  交集          {len(both)}")
    print(f"  仅 SNMP 有    {len(only_snmp)}")
    print(f"  仅 CLI 有     {len(only_cli)}")
    print(f"  一致率        {len(both)/max(1,len(cli)):.1%}\n")

    print("=== 交集条目逐条核对 VLAN 与端口 ===")
    vlan_ok = port_ok = 0
    checked = min(len(both), 400)
    samples = []
    for mac in list(both)[:400]:
        s, c = snmp[mac], cli[mac]
        if s["vlan"] == int(c["vlan_id"]):
            vlan_ok += 1
        if s["port"] == IFINDEX_BY_NAME.get(c["destination_port"]):
            port_ok += 1
        if len(samples) < 5:
            samples.append((mac, s["vlan"], c["vlan_id"], s["port"], c["destination_port"]))
    print(f"  VLAN 一致    {vlan_ok}/{checked}")
    print(f"  端口 ifIndex 一致 {port_ok}/{checked}\n")
    print(f"  {'MAC':<20} {'SNMP VLAN':>10} {'CLI VLAN':>9}  {'SNMP ifIndex':>12}  {'CLI 端口':<12}")
    for mac, sv, cv, sp_, cp in samples:
        print(f"  {mac:<20} {sv:>10} {cv:>9}  {sp_:>12}  {cp:<12}")

    print("\n=== 端口对照 ===")
    cli_ports = Counter(r["destination_port"] for r in cli.values())
    print(f"  CLI 端口分布 {dict(cli_ports)}")
    print(f"  SNMP ifIndex 分布 {dict(Counter(v['port'] for v in snmp.values()))}")

    if only_cli:
        print(f"\n  仅 CLI 有的 MAC（老化/新增）例：{sorted(only_cli)[:5]}")
    if only_snmp:
        print(f"  仅 SNMP 有的 MAC 例：{sorted(only_snmp)[:5]}")

    ratio = len(both) / max(1, len(cli))
    ok = ratio >= 0.95 and vlan_ok == checked and port_ok == checked
    print(f"\n判定：hwdbDynFdbTable {'可用，可替代 Q-BRIDGE 作 SNMP 主路径' if ok else '不可用'}"
          f"（一致率 {ratio:.1%}，VLAN {vlan_ok}/{checked}，端口 {port_ok}/{checked}）")


if __name__ == "__main__":
    asyncio.run(main())