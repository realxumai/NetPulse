"""VLAN 出口位图的定点读与解码。V7 §5.5 预检第 2 条（跨交换机放行）。

## 为什么必须定点 GET，不能 walk

S5720-52P-LI-AC 预建了 VLAN 1–4094。整列 `dot1qVlanStaticEgressPorts` 走一遍
**65–67 秒**，`dot1qVlanStaticName` 走一遍 **78.71 秒**（现场实测，§5.5）。
按 `PRECHECK_TTL = 1 小时` × 200 台算，per-host 锁要占 **≈3.9 小时/小时**。
定点 GET 一个实例**不到 1 秒**。本模块因此只调 `snmp_walk.get_instance`，
一次一个实例——**不提供「顺手走几步」的参数**，否则早晚有人用它绕过上面这条。

## 位图不是「按 RFC 解」就完事：位序随固件变，而且**两个叶不一样**

`PortList` 是 OCTET STRING：第 1 个八位组表示端口 1–8，组内最高位是最小号端口
（`vendor/mibs/huawei/Q-BRIDGE-MIB` 第 118–129 行原文）。按这个解，位 k（从 0 数）
对应**桥端口 k+1**，下称偏移 **1**；偏移 **0** 表示位 k = 桥端口 k。

现场判据不是「看着像」，而是同一台设备上三条来源逐口对：

1. `display vlan <vid>` 的 `UT:` / `TG:` 清单 —— 设备自己的运行态答案；
2. `dot1qVlanStaticUntaggedPorts.<vid>` / `dot1qVlanStaticEgressPorts.<vid>` 两条位图；
3. `dot1dBasePortIfIndex` —— 桥端口号 ↔ ifIndex。

实测（12 种固件、每种一台，逐口比过；明细 `test/2026-10-20-vlan-egress/offset_verify.json`）：

| 固件 | `…EgressPorts` | `…UntaggedPorts` |
|---|---|---|
| `V100R006C05`（319 / 820 / 822 三台） | **0** | 0 |
| `V200R008C00SPC500` | **1** | 0 |
| `V200R010C00SPC600` | **1** | 0 |
| `V200R011C10SPC600` | **1** | 0 |
| `V200R019C00SPC500` | 1 | 1 |
| `V200R019C10SPC500` | 1 | 1 |
| `V200R020C10SPC500` | 1 | 1 |
| `V200R021C00SPC100` | 1 | 1 |
| `V200R021C01SPC200` | 1 | 1 |
| `V200R021C10SPC600` | 1 | 1 |
| `V200R022C00SPC500` | 1 | 1 |
| `V600R023C00SPC500` | 1 | 1 |

**两个叶的偏移可以不同，不能互相推断。** 这一点已经踩过：先用 untagged 定位序
（在 R006–R011 上是 0），再把同一个偏移套给 egress，于是上联口整体错一位——
`111 / VLAN 195` 因此被判成 `fail`，而它实际放行。**空看「都是 PortList」
就假设两者一致，是这次唯一真正危险的地方**：egress 错一位意味着「这条上联放不放行」
的答案取自邻口。

**不要把它写成「按版本号大小判断」。** `V600R023` 是 VRP8、`V100R006` 是 VRP5，
版本号大小不构成同一序列；只认精确固件串，未实测的固件一律 `unknown`。

## 另一条实测行为：没配过 VLAN 的口会出现在**每个** VLAN 的 egress 里

`display vlan 93` 在 111 上说 `UT:{13..16} TG:{8,52}`，而 egress 位图解出来还多
`17..47,49..51` —— 这些恰好是该机 `link_type` 为空的端口（出厂默认 hybrid）。
362 多出 `49..52`、340 多出 `21,22,24..27`，逐台都对得上「`link_type IS NULL`」。

后果只有一个：**拿 egress 去问一个「没配过 VLAN 的口」是否放行某 VLAN，答案会是「放行」**。
所以 `check_uplink_egress` 要求调用方给出该口的 `link_type`，不是 `trunk` 就
直接 `unknown`（`port_not_trunk`）。预检路径上的边本来就该是配好的 trunk 上联，
这条护栏不会误伤正常路径。

## 新增固件怎么入册

跑 `test/2026-10-20-vlan-egress/verify_egress_offsets.py`，它把 `display vlan` 与
两条位图逐口对，输出每种偏移的 `exact` / `missing` / `extra`。
把 **egress** 那一列补进 `EGRESS_OFFSET_BY_FIRMWARE`，并把输出留档。
**照抄别人的固件表不算入册**；也不要只看懂一台就替整个系列下结论
（`V200R019` 与 `V200R011` 就差这一位）。
"""

from __future__ import annotations

from .snmp_walk import get_instance, walk_column

# `dot1qVlanStaticEntry 2 / 4 / 1`（`vendor/mibs/huawei/Q-BRIDGE-MIB` 1156–1235 行）。
EGRESS_PORTS = "1.3.6.1.2.1.17.7.1.4.3.1.2"
UNTAGGED_PORTS = "1.3.6.1.2.1.17.7.1.4.3.1.4"
STATIC_NAME = "1.3.6.1.2.1.17.7.1.4.3.1.1"

# 桥端口号 → ifIndex。`dot1dBasePortIfIndex`，索引是 `dot1dBasePort`（1 起）。
BRIDGE_BASE_PORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"

# 只有 `walk_column` 认的参数。传给 `get_instance` 会 `TypeError`，所以分开放。
_WALK_ONLY_KWARGS = {"method"}

# `dot1qVlanStaticEgressPorts` 的位序。**只认精确固件串，没实测的就是没有。**
EGRESS_OFFSET_BY_FIRMWARE: dict[str, int] = {
    "V100R006C05": 0,
    "V200R008C00SPC500": 1,
    "V200R010C00SPC600": 1,
    "V200R011C10SPC600": 1,
    "V200R019C00SPC500": 1,
    "V200R019C10SPC500": 1,
    "V200R020C10SPC500": 1,
    "V200R021C00SPC100": 1,
    "V200R021C01SPC200": 1,
    "V200R021C10SPC600": 1,
    "V200R022C00SPC500": 1,
    "V600R023C00SPC500": 1,
}


def portlist_offset(firmware: str | None) -> int | None:
    """固件串 → `EgressPorts` 的位图偏移。没实测过就是 `None`。"""
    if not firmware:
        return None
    return EGRESS_OFFSET_BY_FIRMWARE.get(firmware.strip())


def bit_positions(octets: bytes) -> list[int]:
    """位图 → 置位的位序号（0 起，组内最高位在前）。不含端口语义。"""
    positions = []
    for index, byte in enumerate(octets):
        for bit in range(8):
            if byte & (0x80 >> bit):
                positions.append(index * 8 + bit)
    return positions


def parse_port_list(octets: bytes, *, offset: int) -> set[int]:
    """位图 → 桥端口号集合。`offset` 必须显式给，**没有默认值**。

    不给默认值是故意的：这个函数唯一的坑就是偏移，默认值会让调用点悄悄
    用一个「看起来合理」的数。`offset=1` 是 RFC（位 k = 端口 k+1），
    `offset=0` 是 R011 及更早固件的实现（位 k = 端口 k）。
    """
    if offset not in (0, 1):
        raise ValueError(f"offset 只有 0 / 1 两种实测形态，收到 {offset!r}")
    return {position + offset for position in bit_positions(octets)}


def _ifindex_of(oid: str, base: str) -> int | None:
    if not oid.startswith(base + "."):
        return None
    try:
        return int(oid[len(base) + 1:])
    except ValueError:
        return None


async def bridge_port_map(credentials, userdata, *, walk=None, **kwargs) -> dict:
    """桥端口号 → ifIndex。`completed=False` 时 `map` 是残表，`state` 仍是 `error`。

    **残表不能拿来反查端口**：漏掉的那几行会让「这个 ifIndex 找不到桥端口号」，
    与「这个 ifIndex 本来就不是二层口」在返回值上一样。§4.5 那条
    「残表和表就这么小长得一样」在这里同样成立。
    """
    walk = walk or walk_column
    rows, report = await walk(credentials, userdata, BRIDGE_BASE_PORT_IFINDEX, **kwargs)
    mapping = {}
    for oid, value in rows:
        port = _ifindex_of(oid, BRIDGE_BASE_PORT_IFINDEX)
        if port is None:
            continue
        try:
            mapping[port] = int(value)
        except (TypeError, ValueError):
            continue
    if not report.get("completed"):
        return {"state": "error", "map": mapping,
                "error": report.get("error") or report.get("stop_reason")}
    return {"state": "ok", "map": mapping, "error": None}


def _verdict(status: str, reason: str, **extra) -> dict:
    return {"status": status, "reason": reason, **extra}


async def read_vlan_egress(credentials, userdata, *, firmware: str | None,
                           vlan_id: int, port_ifindex: int | None = None,
                           get=None, walk=None, **kwargs) -> dict:
    """这台设备上放行 `vlan_id` 的**桥端口集合**。设备层，不判单口。

    返回：
    - `{"status": "ok", "ports": {桥端口号}, "ifindex_to_bridge": {ifIndex: 桥端口号},
       "offset": int, "bridge_port": int|None}`
    - `{"status": "unknown"|"fail", "reason": str, "detail": str|None}`

    **egress 位图按 VLAN 索引，与端口无关**：同一台设备要判好几个上联口时，
    桥端口表 walk 一次、egress GET 一次就够，不要一个口读一遍。
    预检（§5.5 第 2 条）正是这么用的——路径上每台设备只读一次。

    `port_ifindex` 给了就顺带把这个 ifIndex 解析成桥端口号；**解析不了直接
    `unknown`，不再去读 egress**——那是「这个口根本不是二层口」，
    读了位图也是白读。
    """
    offset = portlist_offset(firmware)
    if offset is None:
        return _verdict("unknown", "firmware_unmeasured",
                        detail=f"固件 {firmware!r} 的 PortList 位序没有实测")

    # `walk_column` 认 `method`，`get_instance` 不认；两个都认 `snmp_timeout` / `snmp_retries`。
    # **不把 `**kwargs` 原样喂给两边**：多一个 `method` 就是运行期 `TypeError`，
    # 而且会在预检里抛，不是启动时能发现的错。
    get_kwargs = {key: value for key, value in kwargs.items()
                  if key not in _WALK_ONLY_KWARGS}

    bridge = await bridge_port_map(credentials, userdata, walk=walk, **kwargs)
    if bridge["state"] != "ok":
        return _verdict("unknown", "bridge_table_incomplete",
                        detail=bridge["error"])

    ifindex_to_bridge = {ifindex: port for port, ifindex in bridge["map"].items()}
    bridge_port = None
    if port_ifindex is not None:
        candidates = [port for port, ifindex in bridge["map"].items()
                      if ifindex == port_ifindex]
        if not candidates:
            return _verdict("unknown", "port_not_bridge",
                            detail=f"ifIndex {port_ifindex} 不在桥端口表里")
        if len(candidates) > 1:
            # 同一 ifIndex 对应多个桥端口：栈口的常态。位图里两个位都可能置位，
            # 取哪个都不算错，但「都在」与「只有一个在」含义不同，不猜。
            return _verdict("unknown", "port_ambiguous",
                            detail=f"ifIndex {port_ifindex} 对应桥端口 {sorted(candidates)}")
        bridge_port = candidates[0]

    get = get or get_instance
    read = await get(credentials, userdata, f"{EGRESS_PORTS}.{vlan_id}",
                     **get_kwargs)
    if read["state"] in ("timeout", "error"):
        return _verdict("unknown", f"egress_{read['state']}", detail=read["error"])
    if read["state"] == "absent":
        # `absent` 有两种含义，用预检第 1 条那个叶分开：`dot1qVlanStaticName`
        # 也 `absent` = 这台没有这个 VLAN（判 `fail`，跟上一条的结论一致）；
        # name 有值（哪怕是空串）= VLAN 在，是 egress 这一叶没实现 → `unknown`。
        # 只多一次 GET，且只在这条罕见分支上。
        name = await get(credentials, userdata,
                         f"{STATIC_NAME}.{vlan_id}", **get_kwargs)
        if name["state"] == "absent":
            return _verdict("fail", "vlan_absent",
                            detail="egress 与 name 都报 noSuchInstance")
        if name["state"] in ("timeout", "error"):
            return _verdict("unknown", f"name_{name['state']}", detail=name["error"])
        return _verdict("unknown", "egress_absent", detail=read["error"])

    try:
        ports = parse_port_list(read["value"].asOctets(), offset=offset)
    except (AttributeError, TypeError) as exc:
        return _verdict("unknown", "egress_not_octets",
                        detail=f"{type(exc).__name__}: {exc}")

    return {"status": "ok", "reason": "egress_read", "ports": ports,
            "ifindex_to_bridge": ifindex_to_bridge, "offset": offset,
            "bridge_port": bridge_port}


async def check_uplink_egress(credentials, userdata, *, firmware: str | None,
                              vlan_id: int, port_ifindex: int,
                              port_link_type: str | None,
                              get=None, walk=None, **kwargs) -> dict:
    """这台设备的 `port_ifindex` 是否放行 `vlan_id`。返回 `pass` / `fail` / `unknown`。

    `port_link_type` 来自 `switch_ports.link_type`（CLI 备份里读到的 `port link-type`）。
    **必须是 `trunk`**，否则 `unknown`：实测「没有显式 VLAN 配置的口」会出现在
    **每一个** VLAN 的 egress 位图里（原因见模块 docstring），拿它去问会得到假 `pass`。

    `unknown` 的每一种成因都带自己的 `reason`，**不要合并成一句「读不到」**：
    未实测固件、端口不是 trunk、桥端口表没走完、端口不在表里、GET 超时、GET 报错，
    这六种的处置完全不同（前两种要补数据，后四种要查网络）。

    **`absent` 也记 `unknown`，不记 `fail`。** `dot1qVlanStaticEgressPorts` 是
    read-create 列，`noSuchInstance` 既可能是「这个 VLAN 没静态配置」，
    也可能是「这个 agent 没实现这一列」（`V200R022C00SPC500` 上就见过整条返回
    `noSuchInstance`，而同台的 `192` 是好的）。分不清就不能写成 `fail`——
    §5.5 的原则是「不把未读当成没有」；而 `fail` 会把路径判死、让
    `isolate_vlan` 降级成 `shutdown`，一个分不清的读数不该有这种后果。
    真要判「VLAN 在本机不存在」，那是预检第 1 条用 `dot1qVlanStaticName` 的事。

    读到**全 0 位图**是确定的 `fail`：设备明确说这个 VLAN 没有任何出口端口，
    上联自然不在里面。
    """
    if port_link_type != "trunk":
        # 空值也落这里：没读到 link_type 时不能假设它是 trunk。
        return _verdict("unknown", "port_not_trunk",
                        detail=f"link_type={port_link_type!r}")

    result = await read_vlan_egress(credentials, userdata, firmware=firmware,
                                    vlan_id=vlan_id, port_ifindex=port_ifindex,
                                    get=get, walk=walk, **kwargs)
    if result["status"] != "ok":
        return _verdict(result["status"], result["reason"],
                        detail=result.get("detail"))
    bridge_port = result["bridge_port"]
    if bridge_port in result["ports"]:
        return _verdict("pass", "uplink_in_egress", bridge_port=bridge_port,
                        offset=result["offset"], ports=sorted(result["ports"]))
    return _verdict("fail", "uplink_not_in_egress", bridge_port=bridge_port,
                    offset=result["offset"], ports=sorted(result["ports"]))



