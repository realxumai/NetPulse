"""V600（192.128.241.187）的 SNMP↔CLI 对账。

**为什么要对账**：这台现在 `mac_source = snmp_l2mam`，但 V7 §4.3.3 记着一条
"V600 上 hwdbDynFdbTable 对 VLAN 179 的上联口 10GE1/0/1 少报 17 条"的覆盖缺口，
成因**至今未查清**。只看到「有行、能解码」不足以信任它——
**「能读」和「读全」是两件事**，§4.3 的空表/少表语义会把少读当成设备上就这些 MAC。

所以这里做 §15.1 那一套：**同一时刻**两侧取数、统一 MAC 归一化，再逐项比对。
时间差必须落在老化窗口（300 秒）的一个很小的比例内，否则结论不成立。
"""

import asyncio
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402

L2MAM_PORT = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"

# CLI 侧的 MAC **分隔符不固定**，三种都见过：
#   2432-aee4-6a78   (横线，每组 4 位)
#   2432.aee4.6a78   (点，每组 4 位)
#   2432:aee4:6a78   (冒号，每组 4 位)  ← V600 实测是这种
# **必须三种都认，否则交集恒为 0**，脚本会给出一个「SNMP 一条都不匹配 CLI」的
# 假结论——2026-10-13 我就在这个坑上栽过（NOTES §14.1 记过一次，今天又踩）。
_CLI_MAC = re.compile(r"\b([0-9a-fA-F]{4})[-.: ]([0-9a-fA-F]{4})[-.: ]([0-9a-fA-F]{4})\b")
# 也认已经是 2 位一组的写法（部分新固件这么输出）
_CLI_MAC_PAIR = re.compile(r"\b([0-9a-fA-F]{2}(?:[-.:][0-9a-fA-F]{2}){5})\b")


def normalize(text):
    """把 CLI 输出的 MAC 归一化成**六段两字节**的集合，与 SNMP 侧完全同形。

    CLI 输出 `2432:aee4:6a78`（4-4-4 共 12 位十六进制），
    SNMP 输出 `24:32:ae:e4:6a:78`（2-2-2-2-2-2）。**两者是同一个地址的两种写法**，
    必须都展开成六段才能比较。

    只把分组用冒号连起来是不够的——那样得到 `2432:aee4:6a78`，
    与 `24:32:ae:e4:6a:78` 仍然不相等，交集恒为 0。
    **这个坑我在 NOTES §14.1 记过一次，2026-10-13 又踩了。**
    """
    def to_six(hexdigits):
        # 去掉所有分隔符后是 12 位十六进制 = 6 字节
        packed = "".join(ch for ch in hexdigits.lower() if ch in "0123456789abcdef")
        return ":".join(packed[i:i + 2] for i in range(0, 12, 2))

    out = set()
    for m in re.finditer(r"\b([0-9a-fA-F]{2})([-.: ]?)([0-9a-fA-F]{2})([-.: ]?)"
                         r"([0-9a-fA-F]{2})([-.: ]?)([0-9a-fA-F]{2})([-.: ]?)"
                         r"([0-9a-fA-F]{2})([-.: ]?)([0-9a-fA-F]{2})\b", text):
        out.add(to_six("".join(g for i, g in enumerate(m.groups()) if i % 2 == 0)))
    return out


async def snmp_macs(creds, limit=3000, timeout=3, retries=0):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )
    from netpulse.mac_probe import _userdata, _decode_l2mam_index

    engine = SnmpEngine()
    rows, vlans, ports = [], {}, {}
    try:
        target = await UdpTransportTarget.create(
            (creds["ip_address"], 161), timeout=timeout, retries=retries)
        cursor = L2MAM_PORT
        for _ in range(limit):
            try:
                ei, es, _, vbs = await asyncio.wait_for(
                    next_cmd(engine, _userdata(creds), target, ContextData(),
                             ObjectType(ObjectIdentity(cursor))), timeout=timeout * 3)
            except asyncio.TimeoutError:
                return rows, vlans, ports, "timeout"
            if ei or es:
                return rows, vlans, ports, "error"
            oid = str(vbs[0][0])
            if not oid.startswith(L2MAM_PORT + "."):
                return rows, vlans, ports, "end"
            tail = oid[len(L2MAM_PORT) + 1:]
            decoded = _decode_l2mam_index(tail)
            rows.append(tail)
            if decoded:
                mac, vlan, _vsi = decoded
                vlans[vlan] = vlans.get(vlan, 0) + 1
                ports[int(str(vbs[0][1]))] = ports.get(int(str(vbs[0][1])), 0) + 1
            cursor = oid
        return rows, vlans, ports, "cap"
    finally:
        engine.close_dispatcher()


def cli_macs(creds):
    from netmiko import ConnectHandler
    conn = ConnectHandler(
        device_type="huawei_vrp", host=creds["ip_address"],
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=15, timeout=30, fast_cli=False,
    )
    try:
        raw = conn.send_command("display mac-address", read_timeout=60)
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass
    keep = [ln for ln in raw.splitlines()
            if not ln.strip().startswith("Info: The max number of VTY")
            and not ln.strip().startswith("of current current login")]
    return normalize("\n".join(keep)), raw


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

    ip = sys.argv[1] if len(sys.argv) > 1 else "192.128.241.187"
    engine = make_engine(pwd)
    with Session(engine) as s:
        snmp_p = s.scalars(select(CredentialProfile).where(
            CredentialProfile.kind == "snmp", CredentialProfile.enabled == True)).first()
        ssh_p = s.scalars(select(CredentialProfile).where(
            CredentialProfile.kind == "ssh", CredentialProfile.enabled == True)).first()
        creds = _switch_probe_credentials(keys, ip, snmp_p, ssh_p)

    # **先取 SNMP 再取 CLI，并把两个时刻的间隔记下来**——
    # 间隔太长时「SNMP 少报」可能只是老化造成的，不是覆盖缺口。
    t0 = time.time()
    rows, vlans, ports, why = await snmp_macs(creds)
    t_snmp = time.time()
    cli_set, raw = cli_macs(creds)
    t_cli = time.time()

    snmp_set = set()
    undecoded = 0
    from netpulse.mac_probe import _decode_l2mam_index
    for tail in rows:
        d = _decode_l2mam_index(tail)
        if d:
            snmp_set.add(d[0])
        else:
            undecoded += 1

    print("设备", ip)
    print("SNMP 取数时刻 -> CLI 取数时刻 间隔 %.1f 秒（老化窗口 300 秒的 %.1f%%）"
          % (t_cli - t_snmp, 100 * (t_cli - t_snmp) / 300))
    print()
    print("SNMP  原始行数 = %d   结束原因 = %s   解码失败 = %d"
          % (len(rows), why, undecoded))
    print("SNMP  去重 MAC = %d" % len(snmp_set))
    print("SNMP  VLAN 分布 =", dict(sorted(vlans.items())))
    print("SNMP  端口 ifIndex 分布 =", dict(sorted(ports.items())))
    print()
    print("CLI   MAC 数 = %d" % len(cli_set))
    print()
    both = snmp_set & cli_set
    only_snmp = snmp_set - cli_set
    only_cli = cli_set - snmp_set
    print("交集        = %d" % len(both))
    print("仅 SNMP 有  = %d  %s" % (len(only_snmp), sorted(only_snmp)[:6]))
    print("仅 CLI 有   = %d  %s" % (len(only_cli), sorted(only_cli)[:6]))
    if snmp_set:
        print()
        print("一致率(以 SNMP 为准) = %.1f%%" % (100 * len(both) / len(snmp_set)))


if __name__ == "__main__":
    asyncio.run(main())
