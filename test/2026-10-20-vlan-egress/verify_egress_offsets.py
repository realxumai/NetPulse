"""只读：把 `display vlan <vid>` 的 UT / TG 清单与两条 SNMP 位图逐口对。

## 为什么要对三样东西

`dot1qVlanStaticUntaggedPorts` 与 `dot1qVlanStaticEgressPorts` 是**同一条 entry 的两个叶**，
按 MIB 都该是 `PortList`。实测在 `111`（V200R010C00SPC600）上两者**不是同一个编号**：

- untagged 的位 k = 桥端口 k（0 起）；
- egress 的位 k = 桥端口 k+1（RFC）。

只拿 untagged 去定位序（前一个探针就是这么干的），会把 egress 也按 0 起解，
于是上联口差一位——`check_live.py` 在 111/195 上给出的 `fail` 就是这么来的。
**两个叶要各自定位序，不能互相推断。**

## 判据

1. `display vlan` 的 UT / TG 是设备自己的运行态答案；
2. 端口短名（`GE0/0/13`）经 `switch_ports.port_name` 对到 ifIndex，
   再经 `dot1dBasePortIfIndex` 对到桥端口号；
3. 两条位图各按偏移 0 / 1 解，与 UT / TG 比。

`egress` 允许比 `UT ∪ TG` 多出若干口，但**多出来的必须正好是「没有显式 VLAN 配置」
的端口**（`link_type` 为空，出厂默认 hybrid）。这不是宽容，是实测规律：
111 多出 `17..47,49..51`、362 多出 `49..52`，逐台都是 `link_type IS NULL` 的那些口。
**不满足这条就说明 egress 这一列不能用，而不是「差一点也能用」。**

**纯 `display` + SNMP GET/walk，没有副作用。**
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch, SwitchPort  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.snmp_walk import get_instance, walk_column  # noqa: E402
from netpulse.vlan_egress import (  # noqa: E402
    BRIDGE_BASE_PORT_IFINDEX,
    EGRESS_PORTS,
    UNTAGGED_PORTS,
)

_ALIASES = (
    ("XGigabitEthernet", "XGE"),
    ("TenGigabitEthernet", "10GE"),
    ("GigabitEthernet", "GE"),
    ("Ethernet", "Eth"),
)
_PORT_TOKEN = re.compile(r"\b((?:GE|XGE|10GE|40GE|100GE|Eth|MEth)\d+(?:/\d+)*)")

CASES = [
    (319, 195), (820, 300), (822, 192),
    (821, 121),
    (111, 93), (111, 321),
    (2876, 241),
    (851, 189),
    (405, 300),
    (340, 190),
    (362, 7),
    (2820, 191),
    (3173, 62),
    (2825, 192),
    (407, 179),
]


def short_name(name: str) -> str:
    out = name
    for long_name, short in _ALIASES:
        if out.startswith(long_name):
            out = short + out[len(long_name):]
            break
    return out


def bits(octets: bytes) -> list[int]:
    out = []
    for index, byte in enumerate(octets):
        for bit in range(8):
            if byte & (0x80 >> bit):
                out.append(index * 8 + bit)
    return out


def parse_display_vlan(text: str) -> dict:
    """`display vlan` 的 UT / TG 段 → 短端口名集合。

    `UT:` 不一定在行首（`93  common  UT:GE0/0/13(D) ...`），所以按**子串**找，
    取本行最后出现的那个标签；后续续行沿用同一个模式，直到遇到没有端口名的行。
    """
    untagged, tagged = set(), set()
    mode = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        ut_pos = stripped.find("UT:")
        tg_pos = stripped.find("TG:")
        if ut_pos >= 0 or tg_pos >= 0:
            if tg_pos > ut_pos:
                mode, stripped = tagged, stripped[tg_pos + 3:]
            else:
                mode, stripped = untagged, stripped[ut_pos + 3:]
        elif mode is None:
            continue
        elif not _PORT_TOKEN.search(stripped):
            mode = None
            continue
        for token in _PORT_TOKEN.findall(stripped):
            mode.add(token)
    return {"ut": untagged, "tg": tagged}


async def check(session, keys, switch_id: int, vlan: int) -> dict:
    switch = session.get(Switch, switch_id)
    credentials = _probe_credentials(keys, switch)
    userdata = _userdata(credentials)

    rows, report = await walk_column(credentials, userdata, BRIDGE_BASE_PORT_IFINDEX,
                                     method="bulk", snmp_timeout=8, snmp_retries=1)
    if not report.get("completed"):
        return {"switch_id": switch_id, "vlan": vlan,
                "error": f"bridge walk incomplete: {report.get('error')}"}
    bridge_of = {}
    for oid, value in rows:
        suffix = oid[len(BRIDGE_BASE_PORT_IFINDEX) + 1:]
        try:
            bridge_of[int(suffix)] = int(value)
        except ValueError:
            continue

    ports = list(session.scalars(
        select(SwitchPort).where(SwitchPort.switch_id == switch_id)))
    short_to_ifindex = {short_name(p.port_name): p.port_ifindex for p in ports}
    ifindex_to_bridge = {ifindex: port for port, ifindex in bridge_of.items()}
    unconfigured = {ifindex_to_bridge[p.port_ifindex] for p in ports
                    if p.link_type is None and p.port_ifindex in ifindex_to_bridge}

    channel = connect(switch, keys)
    try:
        text = channel.read_vlan(vlan)
    finally:
        close_channel(channel)
    cli = parse_display_vlan(text)
    cli_ut = {ifindex_to_bridge[short_to_ifindex[name]]
              for name in cli["ut"] if name in short_to_ifindex}
    cli_tg = {ifindex_to_bridge[short_to_ifindex[name]]
              for name in cli["tg"] if name in short_to_ifindex}
    cli_all = cli_ut | cli_tg

    result = {"switch_id": switch_id, "fw": switch.firmware_version, "vlan": vlan,
              "cli_ut": sorted(cli_ut), "cli_tg": sorted(cli_tg),
              "unconfigured_ports": sorted(unconfigured)}
    result["cli_ports"] = sorted(set(cli["ut"]) | set(cli["tg"]))
    result["cli_unmapped"] = sorted(
        (set(cli["ut"]) | set(cli["tg"])) - set(short_to_ifindex))
    for label, base, expected in (("untagged", UNTAGGED_PORTS, cli_ut),
                                  ("egress", EGRESS_PORTS, cli_all)):
        got = await get_instance(credentials, userdata, f"{base}.{vlan}")
        result[label] = {"state": got["state"]}
        if got["state"] != "value":
            continue
        positions = bits(got["value"].asOctets())
        for offset in (0, 1):
            decoded = {position + offset for position in positions}
            result[label][f"offset{offset}"] = {
                "ports": sorted(decoded),
                "missing": sorted(expected - decoded),
                "extra": sorted(decoded - expected),
                "extra_is_unconfigured": (decoded - expected) <= unconfigured,
                "exact": decoded == expected,
            }
    return result


async def main() -> int:
    keys = load_keys(load_master().decode("ascii"))
    out = []
    with Session(make_engine(load_password())) as session:
        for switch_id, vlan in CASES:
            try:
                item = await check(session, keys, switch_id, vlan)
            except Exception as exc:  # noqa: BLE001 - 探针要能一台失败继续下一台
                item = {"switch_id": switch_id, "vlan": vlan,
                        "error": f"{type(exc).__name__}: {exc}"}
            out.append(item)
            print(f"== {switch_id} {item.get('fw', '')} VLAN {vlan} {item.get('error', '')}")
            if "error" in item:
                continue
            print(f"   cli UT {item['cli_ut']}")
            print(f"   cli TG {item['cli_tg']}")
            print(f"   cli 未映射的端口名 {item['cli_unmapped']}")
            for leaf in ("untagged", "egress"):
                value = item[leaf]
                if "offset0" not in value:
                    print(f"   {leaf}: state={value.get('state')}")
                    continue
                for offset in (0, 1):
                    info = value[f"offset{offset}"]
                    print(f"   {leaf} offset{offset}: exact={info['exact']} "
                          f"missing={info['missing']} extra={info['extra']} "
                          f"extra_all_unconfigured={info['extra_is_unconfigured']}")

    path = Path(__file__).with_name("offset_verify.json")
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n写入 {path}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(asyncio.run(main()))
