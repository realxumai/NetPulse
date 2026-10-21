"""定点 GET 一个 VLAN 的出口/未打标位图，**判断 PortList 的位序到底是哪一种**。

## 为什么需要这个探针

`dot1qVlanStaticEgressPorts` 是 `PortList`（OCTET STRING 位图）。RFC 2674 的写法是
「第一个八位组表示端口 1–8，组内最高位是最小号端口」。但 2026-10-19 在 `319`
（V100R006C05）上取到的 `dot1qVlanCurrentEgressPorts` 样本 `000060000000000000`
按 RFC 解出来是 **18、19**，而该台的 `dot1dBasePortIfIndex` 只有 18 行、
`dot1qPvid` 里 PVID=1 的恰好是 **17、18**——**差一位**。

差一位不是小事：预检要回答「这条上联放行了这个 VLAN 吗」，错一位就会把
邻口当成上联口，`pass`/`fail` 全反。而这两个结论一个会放行一次假隔离，
一个会把好路径判死。**所以先量，不定论。**

## 判据（用设备自己的另一张表交叉验证，不靠文档）

同一台设备上取三张表：

1. `dot1qPvid.<bridgePort>` —— 每个桥端口的 PVID（索引是**桥端口号**，1 起）；
2. `dot1qVlanStaticUntaggedPorts.<vid>` —— 该 VLAN 的**未打标**端口位图；
3. `dot1qVlanStaticEgressPorts.<vid>` —— 该 VLAN 的**出口**端口位图（含 trunk 的 tagged）。

对「纯 access 交换机」上的业务 VLAN，未打标集合应当**正好等于**
`{桥端口 b : dot1qPvid[b] == vid}`。于是：

- 若「1 起」解码恰好等于这个集合 → 位序按 RFC；
- 若「0 起」（整体右移一位）才等于 → 该固件的位图是 0 起编号。

两条都不等于时不硬判，原样输出让下一个人看。

## 安全

**只读**：`walk_column`（PVID / 桥端口映射）与 `get_instance`（定点 GET 两个位图叶）。
不写库、不下发命令、不碰 `VLAN` 表以外的任何东西。不读整张 VLAN 表。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.checks import DOT1Q_PVID  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.snmp_source import BRIDGE_BASE_PORT_IFINDEX  # noqa: E402
from netpulse.snmp_walk import get_instance, walk_column  # noqa: E402

HW_PORT_IFINDEX = "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2"
STATIC_EGRESS = "1.3.6.1.2.1.17.7.1.4.3.1.2"
STATIC_UNTAGGED = "1.3.6.1.2.1.17.7.1.4.3.1.4"
STATIC_NAME = "1.3.6.1.2.1.17.7.1.4.3.1.1"

# 与产品默认一致（`snmp_walk.DEFAULT_SNMP_TIMEOUT / DEFAULT_SNMP_RETRIES`）。
# 之前用 4/0 抓样本，`2876` 的 `dot1dBasePortIfIndex` 在第 12 行就超时了——
# **残表参与比对会得出一个假的「两种编号都不匹配」**，正是 AGENTS 里
# 「残表和表就这么小在返回值上长得一样」的现场版。
TIMEOUT = 8.0
RETRIES = 1



def index_of(oid: str, base: str) -> int | None:
    if not oid.startswith(base + "."):
        return None
    try:
        return int(oid[len(base) + 1:])
    except ValueError:
        return None


def auto_vlans(session: Session, switch_id: int) -> list[int]:
    """挑「成员少」的业务 VLAN：成员越少，位序差一位越容易被看出来。

    取库里 `switch_ports.access_vlan` 的分布，按成员数升序取最多 4 个。
    **这只是挑样本，不是判据**——判据是位图与 PVID/CLI 的比对。
    """
    from netpulse.models import SwitchPort

    counts: dict[int, int] = {}
    for port in session.scalars(
        select(SwitchPort).where(SwitchPort.switch_id == switch_id)
    ):
        if port.access_vlan:
            counts[port.access_vlan] = counts.get(port.access_vlan, 0) + 1
    ordered = sorted(counts, key=lambda vlan: (counts[vlan], vlan))
    return ordered[:4]


def bits_to_positions(octets: bytes) -> list[int]:
    """位图 → 「第几个 bit」（0 起，MSB 在前）。编号由调用方加偏移。"""
    out = []
    for index, byte in enumerate(octets):
        for bit in range(8):
            if byte & (0x80 >> bit):
                out.append(index * 8 + bit)
    return out


def hex_of(value) -> str:
    octets = value.asOctets()
    return octets.hex()


def decode(hex_text: str) -> dict:
    octets = bytes.fromhex(hex_text)
    positions = bits_to_positions(octets)
    return {
        "hex": hex_text,
        "octets": len(octets),
        "bit_positions": positions,
        "ports_rfc_1based": [p + 1 for p in positions],
        "ports_shifted_0based": list(positions),
    }


async def read_switch(session: Session, keys, switch: Switch, vlans: list[int],
                      absent_vlan: int) -> dict:
    credentials = _probe_credentials(keys, switch)
    userdata = _userdata(credentials)

    pvid_rows, pvid_report = await walk_column(
        credentials, userdata, DOT1Q_PVID, method="next",
        snmp_timeout=TIMEOUT, snmp_retries=RETRIES)
    bridge_rows, bridge_report = await walk_column(
        credentials, userdata, BRIDGE_BASE_PORT_IFINDEX, method="next",
        snmp_timeout=TIMEOUT, snmp_retries=RETRIES)
    hw_rows, hw_report = await walk_column(
        credentials, userdata, HW_PORT_IFINDEX, method="next",
        snmp_timeout=TIMEOUT, snmp_retries=RETRIES)

    pvid = {}
    for oid, value in pvid_rows:
        port = index_of(oid, DOT1Q_PVID)
        if port is not None:
            pvid[port] = int(value)
    bridge_ifindex = {}
    for oid, value in bridge_rows:
        port = index_of(oid, BRIDGE_BASE_PORT_IFINDEX)
        if port is not None:
            bridge_ifindex[port] = int(value)
    hw_ifindex = {}
    for oid, value in hw_rows:
        port = index_of(oid, HW_PORT_IFINDEX)
        if port is not None:
            hw_ifindex[port] = int(value)

    from netpulse.models import SwitchPort

    ports = {
        port.port_ifindex: port.access_vlan
        for port in session.scalars(
            select(SwitchPort).where(SwitchPort.switch_id == switch.id))
    }

    findings = []
    for vlan in vlans:
        egress = await get_instance(
            credentials, userdata, f"{STATIC_EGRESS}.{vlan}", snmp_timeout=TIMEOUT, snmp_retries=RETRIES)
        untagged = await get_instance(
            credentials, userdata, f"{STATIC_UNTAGGED}.{vlan}", snmp_timeout=TIMEOUT, snmp_retries=RETRIES)
        name = await get_instance(
            credentials, userdata, f"{STATIC_NAME}.{vlan}", snmp_timeout=TIMEOUT, snmp_retries=RETRIES)
        pvid_ports = sorted(port for port, value in pvid.items() if value == vlan)
        item = {
            "vlan": vlan,
            "pvid_ports": pvid_ports,
            "name_state": name["state"],
            "name": None if name["state"] != "value" else str(name["value"]),
            "egress_state": egress["state"],
            "egress_error": egress["error"],
            "untagged_state": untagged["state"],
            "untagged_error": untagged["error"],
        }
        if egress["state"] == "value":
            item["egress"] = decode(hex_of(egress["value"]))
        if untagged["state"] == "value":
            decoded = decode(hex_of(untagged["value"]))
            item["untagged"] = decoded
            if pvid_ports:
                item["untagged_matches_rfc_1based"] = sorted(decoded["ports_rfc_1based"]) == pvid_ports
                item["untagged_matches_shifted_0based"] = sorted(decoded["ports_shifted_0based"]) == pvid_ports
            # **独立来源交叉验证**：把位图按两种编号映射成 ifIndex，再与
            # `switch_ports.access_vlan`（来自 `display current-configuration`，不是 SNMP）比。
            # 单看 PVID 表会有一个「两边一起偏移」的漏洞，换一条来源就没有了。
            cli_ifindex = sorted(
                ifindex for ifindex, access in ports.items() if access == vlan)
            if cli_ifindex:
                item["cli_ifindex"] = cli_ifindex
                for label, key in (("rfc_1based", "ports_rfc_1based"),
                                   ("shifted_0based", "ports_shifted_0based")):
                    mapped = sorted(
                        bridge_ifindex[port] for port in decoded[key]
                        if port in bridge_ifindex)
                    item[f"untagged_ifindex_{label}"] = mapped
                    item[f"untagged_ifindex_{label}_matches_cli"] = mapped == cli_ifindex
        findings.append(item)

    absent = await get_instance(
        credentials, userdata, f"{STATIC_EGRESS}.{absent_vlan}", snmp_timeout=TIMEOUT, snmp_retries=RETRIES)
    absent_name = await get_instance(
        credentials, userdata, f"{STATIC_NAME}.{absent_vlan}", snmp_timeout=TIMEOUT, snmp_retries=RETRIES)

    return {
        "switch_id": switch.id,
        "name": switch.name,
        "firmware": switch.firmware_version,
        "ip": credentials["ip_address"],
        "snmp_version": credentials["snmp_version"],
        "walks": {
            "pvid": {"rows": len(pvid_rows), **pvid_report},
            "bridge_ifindex": {"rows": len(bridge_rows), **bridge_report},
            "hw_port_ifindex": {"rows": len(hw_rows), **hw_report},
        },
        "pvid": pvid,
        "bridge_ifindex": bridge_ifindex,
        "hw_ifindex": hw_ifindex,
        "vlans": findings,
        "absent_vlan": {
            "vlan": absent_vlan,
            "egress_state": absent["state"],
            "egress_error": absent["error"],
            "name_state": absent_name["state"],
            "name_error": absent_name["error"],
        },
        "read_at": None,
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--switch-id", type=int, required=True)
    parser.add_argument("--vlan", type=int, action="append", default=[])
    parser.add_argument("--absent-vlan", type=int, default=4094)
    args = parser.parse_args()

    keys = load_keys(load_master().decode("ascii"))
    with Session(make_engine(load_password())) as session:
        switch = session.get(Switch, args.switch_id)
        if switch is None:
            print(f"没有这台交换机：{args.switch_id}")
            return 2
        vlans = list(args.vlan)
        if not vlans:
            vlans = auto_vlans(session, args.switch_id)
        if not vlans:
            print("没有可用的 VLAN（库里这台没有 access_vlan），请用 --vlan 指定")
            return 3
        result = await read_switch(session, keys, switch, vlans, args.absent_vlan)

    from datetime import datetime, timezone
    result["read_at"] = datetime.now(timezone.utc).isoformat()

    out = Path(__file__).with_name(f"egress_bits_{args.switch_id}.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"switch {result['switch_id']} {result['name']} fw={result['firmware']} "
          f"snmp={result['snmp_version']}")
    for walk, info in result["walks"].items():
        print(f"  walk {walk}: rows={info['rows']} completed={info['completed']} "
              f"stop={info['stop_reason']} err={info['error']}")
    for item in result["vlans"]:
        print(f"  VLAN {item['vlan']}: pvid_ports={item['pvid_ports']} "
              f"name={item['name_state']}/{item['name']!r} "
              f"egress={item['egress_state']} untagged={item['untagged_state']}")
        if "untagged" in item:
            print(f"    untagged hex={item['untagged']['hex'][:24]} "
                  f"rfc1={item['untagged']['ports_rfc_1based']} "
                  f"shift0={item['untagged']['ports_shifted_0based']}")
            print(f"    matches_rfc_1based={item.get('untagged_matches_rfc_1based')} "
                  f"matches_shifted_0based={item.get('untagged_matches_shifted_0based')}")
            if "cli_ifindex" in item:
                print(f"    cli_ifindex={item['cli_ifindex']} "
                      f"rfc1_ifindex_match={item.get('untagged_ifindex_rfc_1based_matches_cli')} "
                      f"shift0_ifindex_match={item.get('untagged_ifindex_shifted_0based_matches_cli')}")
        if "egress" in item:
            print(f"    egress   hex={item['egress']['hex']} "
                  f"rfc1={item['egress']['ports_rfc_1based']} "
                  f"shift0={item['egress']['ports_shifted_0based']}")
    print(f"  absent VLAN {result['absent_vlan']['vlan']}: "
          f"egress={result['absent_vlan']['egress_state']} "
          f"name={result['absent_vlan']['name_state']}")
    print(f"写入 {out}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(asyncio.run(main()))
