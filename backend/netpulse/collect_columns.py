"""一轮里 MAC 以外的读列。值以落盘原文的 `hex` 为准，不用 `str()`。

静态 VLAN 名只解析、不入库。`switch_svis` 记的是三层接口，没有 name 列；
把 `dot1qVlanStaticName` 写进去会把「交换机上有这个 VLAN」说成「这台是它的网关」。
`id=111` 上 4094 行空名是真实现象，解析结果必须把空串留着。
"""

from __future__ import annotations

import re

from netpulse.checks import (
    ARP_NET,
    ARP_PHYS,
    ARP_TYPE,
    DOT1Q_PVID,
    ENT_PHYS_CLASS,
    ENT_PHYS_CONTAINED_IN,
    ENT_PHYS_SERIAL,
    IF_ADMIN_STATUS,
    IF_ALIAS,
    IF_DESCR,
    IF_NAME,
    IF_OPER_STATUS,
    LLDP_LOC_PORT_ID,
    LLDP_REM_CHASSIS,
    LLDP_REM_CHASSIS_SUBTYPE,
    LLDP_REM_PORT_DESC,
    LLDP_REM_PORT_ID,
    LLDP_REM_SYS_NAME,
)
from netpulse.mac import normalize_mac
from netpulse.portname import is_aggregate_port
from netpulse.snmp_source import BRIDGE_BASE_PORT_IFINDEX

# 接口名来自 ifName。Vlanif 是三层口，进 switch_svis，不进可阻断端口表。
_PHYS_PORT = re.compile(
    r"^(?:Ethernet|GigabitEthernet|XGigabitEthernet|MultiGE|MEth|GE|XGE|10GE|40GE|100GE)\d",
)
_VLANIF = re.compile(r"^Vlanif(\d+)$")
# §十二：只接受像接口名的 lldpRemPortId。乱码和纯 ASCII 垃圾都标未识别。
_PORT_ID = re.compile(
    r"^(?:GigabitEthernet|XGigabitEthernet|Ethernet|MultiGE|MEth|GE|XGE|10GE|40GE|100GE)\d+(?:/\d+){1,3}$",
)

ADMIN = {1: "up", 2: "down", 3: "testing"}
OPER = {
    1: "up", 2: "down", 3: "testing", 4: "unknown",
    5: "dormant", 6: "notPresent", 7: "llDown",
}


class ColumnIncomplete(Exception):
    """这一列没走完。残表不能当整表写进库。"""

    def __init__(self, name: str, stop_reason: str | None):
        super().__init__(f"{name} stop_reason={stop_reason}")
        self.name = name
        self.stop_reason = stop_reason


def _require(blob: dict, name: str) -> dict:
    column = blob.get(name) or {}
    if not column.get("completed"):
        raise ColumnIncomplete(name, column.get("stop_reason"))
    return column


def _tail(oid: str, base: str) -> str | None:
    prefix = base + "."
    if not str(oid).startswith(prefix):
        return None
    return str(oid)[len(prefix):]


def _text(value: dict) -> str:
    """OctetString 用 `hex` 解；整数用 `int`。`str` 只在两者都没有时才用。"""
    if value.get("hex"):
        raw = bytes.fromhex(value["hex"])
        for encoding in ("utf-8", "gbk"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw.decode("latin-1")
    if "text" in value and value.get("text_encoding") in ("utf-8", "gbk"):
        return value["text"]
    if "int" in value and value["int"] is not None:
        return str(value["int"])
    if value.get("pretty") is not None:
        return str(value["pretty"])
    return "" if value.get("str") is None else str(value["str"])


def _int(value: dict) -> int | None:
    if "int" in value and value["int"] is not None:
        return int(value["int"])
    text = _text(value)
    return int(text) if text.isdigit() else None


def _indexed(column: dict) -> list[tuple[str, dict]]:
    base = column["oid_base"]
    out = []
    for item in column.get("values") or []:
        tail = _tail(item.get("oid", ""), base)
        if tail is not None:
            out.append((tail, item))
    return out


def port_comment(port_name: str | None, text: str | None) -> str | None:
    """端口注释。空的，以及跟端口名相同的（含 GE / GigabitEthernet 两种写法），都不是注释。"""
    value = (text or "").strip()
    if not value:
        return None
    from netpulse.running_config import name_keys
    if value in name_keys(port_name or ""):
        return None
    return value


def parse_if_table(blob: dict) -> list[dict]:
    """ifIndex 上的名字、描述、管理态、运行态。索引就是 ifIndex。

    **`if_descr` 是可选的**（2026-10-22，W2-1 降频）：它只提供端口描述，
    不参与任何判定，而接口表里的另三列（`if_name` / `if_admin` / `if_oper`）
    是判定链路的地基——**描述列这轮没采，不该把整张接口表丢掉**。
    描述列缺席时 `descr_known=False`，落库时**保留原有描述**。
    """
    names = _indexed(_require(blob, "if_name"))
    # ifAlias 在部分固件上 walk 直接报错、0 行。接口表仍用 ifName，不能因此整表丢掉。
    # ifDescr 经常就是端口名，那不是注释，留空。
    descr_column = blob.get("if_descr") or {}
    descr_known = bool(descr_column.get("completed"))
    descr = ({tail: _text(value) for tail, value in _indexed(descr_column)}
             if descr_known else {})
    alias_column = blob.get("if_alias") or {}
    alias = {}
    if alias_column.get("completed"):
        alias = {tail: _text(value) for tail, value in _indexed(alias_column)}
    admin = {tail: _int(value) for tail, value in _indexed(_require(blob, "if_admin"))}
    oper = {tail: _int(value) for tail, value in _indexed(_require(blob, "if_oper"))}
    rows = []
    for tail, value in names:
        ifindex = int(tail) if tail.isdigit() else None
        if ifindex is None:
            continue
        admin_code = admin.get(tail)
        oper_code = oper.get(tail)
        name = _text(value)[:64]
        raw = (alias.get(tail) or "").strip() or (descr.get(tail) or "").strip()
        rows.append({
            "port_ifindex": ifindex,
            "port_name": name,
            "description": (port_comment(name, raw) or "")[:255],
            "alias_known": bool(alias_column.get("completed")),
            "descr_known": descr_known,
            "admin_status": ADMIN.get(admin_code, "up"),
            "oper_status": OPER.get(oper_code, "unknown"),
        })
    return rows


def parse_arp(blob: dict) -> tuple[list[dict], list[dict]]:
    """四列按 `ipNetToMediaEntry` 的原文顺序拼。返回 (行, 冲突)。

    这张表的索引里没有 VLAN。冲突是「同一台、同一个 IP、两个 MAC」，
    事件里不能编一个 VLAN 号。
    """
    phys = _indexed(_require(blob, "arp_phys"))
    nets = {tail: _text(value) for tail, value in _indexed(_require(blob, "arp_net"))}
    types = {tail: _int(value) for tail, value in _indexed(_require(blob, "arp_type"))}
    rows = []
    for tail, value in phys:
        parts = tail.split(".")
        if len(parts) < 5:
            continue
        mac = _mac_from_value(value)
        if mac is None:
            continue
        ip_text = nets.get(tail) or ".".join(parts[-4:])
        rows.append({
            "ifindex": int(parts[0]),
            "ip": ip_text,
            "mac": mac,
            "arp_type": types.get(tail),
        })
    by_ip: dict[str, set[str]] = {}
    for row in rows:
        by_ip.setdefault(row["ip"], set()).add(row["mac"])
    conflicts = [{"ip": ip, "macs": sorted(macs)} for ip, macs in by_ip.items() if len(macs) > 1]
    return rows, conflicts


def _mac_from_value(value: dict) -> str | None:
    hex_text = value.get("hex") or ""
    if len(hex_text) == 12:
        try:
            return normalize_mac(":".join(hex_text[i:i + 2] for i in range(0, 12, 2)))
        except ValueError:
            return None
    return None


def parse_vlan_names(blob: dict) -> list[dict]:
    """`dot1qVlanStaticName`。空名保留。"""
    column = _require(blob, "vlan_name")
    rows = []
    for tail, value in _indexed(column):
        if not tail.isdigit():
            continue
        rows.append({"vlan_id": int(tail), "name": _text(value)})
    return rows


def parse_bridge_ifindex(blob: dict) -> dict[int, int]:
    """`dot1dBasePortIfIndex` → `{桥端口: ifIndex}`。

    PVID 的索引是**桥端口号**，不是 ifIndex。映射列没走完时**不能**拿残表去反查：
    漏行会让「这个桥端口找不到 ifIndex」与「它本就不是二层口」长得一样，
    所以调用方按 `ColumnIncomplete` 跳过整列，PVID 保留旧值。
    """
    column = _require(blob, "bridge_ifindex")
    out: dict[int, int] = {}
    for tail, value in _indexed(column):
        if not tail.isdigit():
            continue
        ifindex = _int(value)
        if ifindex is not None:
            out[int(tail)] = ifindex
    return out


def parse_pvid(blob: dict, bridge_to_ifindex: dict[int, int] | None) -> list[dict]:
    """PVID 的索引是桥端口号。没有映射就不把桥端口当成 ifIndex。"""
    column = _require(blob, "pvid_qbridge")
    rows = []
    for tail, value in _indexed(column):
        if not tail.isdigit():
            continue
        bridge_port = int(tail)
        pvid = _int(value)
        if pvid is None:
            continue
        item = {"bridge_port": bridge_port, "pvid": pvid, "port_ifindex": None}
        if bridge_to_ifindex is not None:
            item["port_ifindex"] = bridge_to_ifindex.get(bridge_port)
        rows.append(item)
    return rows


def parse_lldp(blob: dict) -> list[dict]:
    """远端邻居。`lldpRemTimeMark` 是索引，0 行不算缺列。"""
    subtype = {tail: _int(value) for tail, value in _indexed(_require(blob, "lldp_rem_4"))}
    chassis = {tail: value for tail, value in _indexed(_require(blob, "lldp_rem_5"))}
    port_id = {tail: value for tail, value in _indexed(_require(blob, "lldp_rem_7"))}
    port_desc = {tail: _text(value) for tail, value in _indexed(_require(blob, "lldp_rem_8"))}
    sysname = {tail: _text(value) for tail, value in _indexed(_require(blob, "lldp_rem_9"))}
    loc_map = _loc_ifindex(blob)
    # 这批华为的 lldpLocPortId 经常是 0 行。索引里的 localPortNum 与接口名末段一致
    # （GigabitEthernet0/0/8 的 8），末段唯一才拿来当 ifIndex。loc 表对上的仍以 loc 为准。
    suffix_map = _suffix_ifindex(blob)
    rows = []
    for tail, value in chassis.items():
        parts = tail.split(".")
        if len(parts) < 3:
            continue
        local_num = int(parts[-2]) if parts[-2].isdigit() else None
        ifindex = None if local_num is None else loc_map.get(local_num)
        if ifindex is None and local_num is not None:
            ifindex = suffix_map.get(local_num)
        kind = subtype.get(tail)
        raw_port = _chassis(subtype.get(tail), port_id.get(tail, {}))[:100]
        recognized = raw_port if _PORT_ID.match(raw_port or "") else None
        rows.append({
            "local_port_num": local_num,
            "local_port_ifindex": ifindex,
            "remote_chassis_id": _chassis(kind, value)[:100],
            "remote_port_id": recognized,
            "remote_port_unrecognized": bool(raw_port) and recognized is None,
            "remote_port_desc": port_desc.get(tail, "")[:300],
            "remote_sys_name": sysname.get(tail, "")[:300],
        })
    return rows


def port_kind(name: str) -> str:
    """`port` 与 `aggregate` 进端口表，`svi` 只记 VLAN 号，其余（环回、NULL）丢掉。

    **`aggregate` 是 2026-10-26 加的（W3-4，V7 §4.5）**：`Eth-Trunk<N>` 这类干道口
    以前一律 `skip`，端口表里就没有行，`settle` 判位置时拿到的是 `role='unknown'`，
    于是干道上的 MAC 被当成「终端位置」——白名单里大量设备的「所在交换机 IP」落到
    汇聚/网关交换机，根因就在这里（现场数据见 `netpulse/portname.py`）。

    进表之后它仍然是 `role='unknown'`（**采集不写角色**），只是**有名字了**，
    判定层才有办法按名字把它排除出「终端位置」。
    """
    if _VLANIF.match(name or ""):
        return "svi"
    if is_aggregate_port(name):
        return "aggregate"
    if _PHYS_PORT.match(name or ""):
        return "port"
    return "skip"


def svi_vlan_id(name: str) -> int | None:
    hit = _VLANIF.match(name or "")
    if hit is None:
        return None
    return int(hit.group(1))


ENTITY_SERIAL_COLUMNS = ("ent_class", "ent_serial", "ent_contained_in")


def parse_entity_serial(blob: dict) -> str | None:
    """整机序列号（ENTITY-MIB 的 `entPhysicalSerialNum`）。

    **主判据（缺一不可）**：`entPhysicalClass == chassis(3)` 且
    `entPhysicalContainedIn == 0` 且 serial 非空：

    - **只认 chassis**：部件行（module / port / fan）上的 serial 是部件自己的号。
      407（CE，V600R023）实测光模块行有 `A4FBLBM`；111 / 2815 的 MPU module 行
      还复制了整机号——「这行有号」不代表「这行是整机」。
    - **再认无父**：chassis 行本该是树根。`SNMP::Info::Entity::entity_derived_serial`
      的判据是「无父**或** chassis」的并集，这里取交集更保守；真机 111 / 2815 / 407
      三台上两个条件完全重叠（`class == 3` ⟺ `contained_in == 0`，2026-10-21 实测）。
    - **serial 非空**：RFC 4133 规定认不出时回零长度串，空串不是序列号。

    **回退（2026-10-22 新增，仅在主判据整表不中时启用）**：chassis 行缺号时，
    取 **`class == module(9)` 且 serial 非空的行，且恰好 1 行才选**——0 行或
    ≥2 行都返回 `None`。

    为什么可以放宽（S2700-18TP/9TP，V100R006C05，.21 / .22 / .25 三台实测，
    `test/2026-10-22-entity-timeout/` 留档）：该固件把整机 ESN 放在**唯一 module
    行**（主板行），chassis 行 serial 恒空；SSH `display elabel` 的
    `[Main_Board] BarCode` 与 module 行 serial **逐字相同**
    （`210235233210J9000367`）——设备自报的同一口径，这就是「module 行 =
    整机号」的硬证据。而同一张表的 port 行是光模块条码
    （`EC142100250030` / `S9185078956`，elabel `[Port_2]` 佐证是 1G SFP），
    **port 永不进回退**——「非空不等于该选」的第二个现场反例。

    保守边界三条：① **恰好 1 个非空 module 行**——框式 / 堆叠的多个 module
    各是板卡号，≥2 行留空不猜；② port / fan / container 等其他 class 永不进
    回退；③ **主判据优先**——chassis 有号的设备（111 / 2815 / 407 / 3172）
    走主判据，回退不改变它们的任何行为。

    参照核查（2026-10-22，AGENTS §1.6 前置步骤）：NetBox snmp-discovery 只认
    chassis、取不到**留空**；`SNMP::Info::entity_derived_serial` 的并集在这三台
    上也取不到（chassis 行命中但 serial 空，descrs 正则的数据源
    `entPhysicalDescr` 在 V100R006 上 walk 三轮全超时，连源都拿不到）。
    **两家参照都没有这个回退——本回退为自写**，理由即上面的 elabel 证据。

    以下仍返回 `None`，调用方**保持库中原值不动**（与 model / firmware 同纪律）：

    ① 任一列没走完——含整棵子树不响应的设备（3172 实测四列全 `timeout`；
       **2026-10-22 已复测证明那是瞬时无响应**，次日同参数 0.06s 走完并落库）；
    ② 走完了但 0 行——设备不实现 `entPhysicalTable`；
    ③ chassis 缺号且**没有唯一非空 module 行**——如只有 port 行有号
       （NetBox snmp-discovery 同款策略：不替设备猜一个它没承认的身份）。

    **剩余风险（已记 V7 §4.3.1）**：「chassis 空 + 唯一非空 module 恰是子卡」
    的组合本现场未实测——若存在会把子卡号当整机号。当前证据下
    （老固件号在主板 module、新固件号在 chassis）该组合不成立，
    记风险、不加猜测性过滤。

    **blob 里三列全都没有时静默返回 None**：离线夹具与 `LLDP_LINK_COLUMNS`
    子集本就不带这三列，那不是「列残了」，不该往 `skipped` 里记。
    """
    if not any(name in blob for name in ENTITY_SERIAL_COLUMNS):
        return None
    classes = {tail: _int(item) for tail, item in _indexed(_require(blob, "ent_class"))}
    parents = {tail: _int(item) for tail, item in _indexed(_require(blob, "ent_contained_in"))}
    rows = [(tail, _text(item).strip())
            for tail, item in _indexed(_require(blob, "ent_serial"))]
    for tail, serial in rows:
        if classes.get(tail) == 3 and parents.get(tail) == 0 and serial:
            return serial
    # 回退：chassis 缺号时的唯一非空 module 行（V100R006 三台 + display elabel 实证）
    fallback = [serial for tail, serial in rows if classes.get(tail) == 9 and serial]
    if len(fallback) == 1:
        return fallback[0]
    return None


def encode_varbind(value) -> dict:
    """把 walk 的原始值收成解析器要的字段。

    OctetString 必须留 `hex`。`str(value)` 会把 MAC 和不可打印端口名打成乱码，
    和「表是空的」分不开。`IpAddress` 不写 `hex`：四字节按文本解码不是点分 IP，
    解析器看到 `hex` 就不会再退回索引里的地址。
    """
    name = type(value).__name__
    if name == "IpAddress" and hasattr(value, "asOctets"):
        raw = bytes(value.asOctets())
        if len(raw) == 4:
            return {"text": ".".join(str(part) for part in raw), "text_encoding": "utf-8"}
    if hasattr(value, "asOctets"):
        raw = bytes(value.asOctets())
        out = {"hex": raw.hex()}
        for encoding in ("utf-8", "gbk"):
            try:
                out["text"] = raw.decode(encoding)
                out["text_encoding"] = encoding
                return out
            except UnicodeDecodeError:
                continue
        out["text"] = raw.decode("latin-1")
        out["text_encoding"] = "latin-1"
        return out
    try:
        return {"int": int(value)}
    except (TypeError, ValueError):
        return {"str": str(value)}


def _loc_ifindex(blob: dict) -> dict[int, int]:
    """本机 loc 端口名对上 ifName 才得到 ifIndex。loc 列缺失或 0 行时返回空映射。"""
    loc = blob.get("lldp_loc_3") or {}
    names = blob.get("if_name") or {}
    if not loc.get("completed") or not names.get("completed"):
        return {}
    by_name = {}
    for tail, value in _indexed(names):
        if tail.isdigit():
            by_name[_text(value)] = int(tail)
    out = {}
    for tail, value in _indexed(loc):
        if not tail.isdigit():
            continue
        ifindex = by_name.get(_text(value))
        if ifindex is not None:
            out[int(tail)] = ifindex
    return out


def _suffix_ifindex(blob: dict) -> dict[int, int]:
    """接口名末段到 ifIndex。末段重复时不猜，例如 GE0/0/1 和 XGE0/0/1 同时在。"""
    names = blob.get("if_name") or {}
    if not names.get("completed"):
        return {}
    groups: dict[int, list[int]] = {}
    for tail, value in _indexed(names):
        if not tail.isdigit():
            continue
        suffix = _text(value).rsplit("/", 1)[-1]
        if suffix.isdigit():
            groups.setdefault(int(suffix), []).append(int(tail))
    return {num: items[0] for num, items in groups.items() if len(items) == 1}


def _chassis(subtype: int | None, value: dict) -> str:
    if subtype == 4:
        mac = _mac_from_value(value)
        if mac:
            return mac
    text = _text(value).strip()
    if text:
        return text
    return value.get("hex") or ""


# 一轮旁路列。不含静态 VLAN 名，也不含 egress PortList：前者不入库，
# 后者一行就是整张 VLAN 表，留给单独的定点 GET。某一列残了只跳过这一列。
SIDE_COLUMNS = (
    ("if_name", IF_NAME),
    ("if_descr", IF_DESCR),
    ("if_admin", IF_ADMIN_STATUS),
    ("if_oper", IF_OPER_STATUS),
    ("if_alias", IF_ALIAS),
    ("arp_phys", ARP_PHYS),
    ("arp_net", ARP_NET),
    ("arp_type", ARP_TYPE),
    ("lldp_rem_4", LLDP_REM_CHASSIS_SUBTYPE),
    ("lldp_rem_5", LLDP_REM_CHASSIS),
    ("lldp_rem_7", LLDP_REM_PORT_ID),
    ("lldp_rem_8", LLDP_REM_PORT_DESC),
    ("lldp_rem_9", LLDP_REM_SYS_NAME),
    ("lldp_loc_3", LLDP_LOC_PORT_ID),
    ("pvid_qbridge", DOT1Q_PVID),
    ("bridge_ifindex", BRIDGE_BASE_PORT_IFINDEX),
    # 整机序列号（ENTITY-MIB，RFC 4133）。设备级标量，不是端口表。
    # 只有 chassis 行（entPhysicalClass=3 且无父）的 serial 才算整机 ESN，
    # 部件行的一律不选——407（CE，V600R023）实测光模块行带自己的
    # 部件序列号 `A4FBLBM`，误选就等于把光模块的号安到整机上。
    # 解析见 parse_entity_serial；列残 / 空表 / 无 chassis 行一律不写。
    ("ent_class", ENT_PHYS_CLASS),
    ("ent_serial", ENT_PHYS_SERIAL),
    ("ent_contained_in", ENT_PHYS_CONTAINED_IN),
)


def side_column_walker(*, column_fn, walk_fn, keys, side_walk, columns_for=None):
    """决定这一轮的旁路列从哪来。

    `column_fn` 是已经备好的原文，优先用它。注入了 `side_walk` 就走它。
    只为 MAC 注入了 `walk_fn`、又没有密钥时，是夹具轮，不再向设备要旁路列。
    其余情况用 `walk_column`。

    `columns_for` 是**按台**给出本轮要走的列（降频用，2026-10-22 W2-1）；
    不给就是全部列。**它必须按台给而不是全局给**——档位是按 `switch_id`
    错开的，同一轮里不同设备要的列不一样。
    """
    if column_fn is not None:
        def from_fn(switch, credentials):
            del credentials
            return column_fn(switch)

        return from_fn
    if side_walk is not None or not (walk_fn is not None and keys is None):
        walker = side_walk

        def live(switch, credentials):
            columns = None
            if columns_for is not None:
                columns = columns_for(switch)
            return walk_side_columns(credentials, walk_fn=walker, columns=columns)

        return live
    return None


LLDP_LINK_COLUMNS = tuple(
    item for item in SIDE_COLUMNS
    if item[0] in {
        "if_name", "lldp_rem_4", "lldp_rem_5", "lldp_rem_7", "lldp_rem_8",
        "lldp_rem_9", "lldp_loc_3",
    }
)


# ---------------------------------------------------------------------------
# 旁路列分档（2026-10-22，W2-1）
#
# **按「用途 + 变化速度」分档，不按耗时分。** 耗时只用来验证档位划得对不对：
# 逐列实测（`test/2026-10-22-w2-1-side-timing/`）显示单列 0.12–3.3 秒，
# 19 列累加就是 2–30 秒——**列数直接线性决定旁路段的耗时**，所以能少采就少采。
#
# | 档 | 每 N 轮 | 列 | 依据 |
# |---|---|---|---|
# | T0 | 1（每轮） | if_name / if_admin / if_oper | **判定链路的地基**：`admin_status` 是 `block_effect` 的判据（端口是否还关着），`oper_status` 是端口健康与 `suspect_cascade` 的输入，`if_name` 是 `port_name` 的真相来源 |
# | T1 | 5 | if_descr / if_alias | 端口描述与别名（员工姓名不脱敏，§十六）。只用于展示，**不参与任何判定**。**`if_alias` 在 822（S2700 / V100R006C05）上恒定超时 15 秒**——每轮都白等一次 |
# | T2 | 10 | arp_phys / arp_net / arp_type | ARP → IP 归属（§4.4 通道二）。IP 与 MAC 的绑定以天计，不是以轮计 |
# | T3 | 20 | lldp_rem_4/5/7/8/9 + lldp_loc_3 | 拓扑。**既有 LLDP 新鲜度口径是 60 分钟**（§5.5 的 `PRECHECK_TTL`），20 轮（按 P=90 秒约 30 分钟）与之相容 |
# | T4 | 60 | pvid_qbridge / bridge_ifindex / ent_class / ent_serial / ent_contained_in | PVID、桥端口映射、整机序列号，都是慢变量。**序列号「一次写入、不每轮重算」**（NetBox 的 chassis 判据、LibreNMS 的 `devices.features` 同款做法，见 §1.6） |
#
# **T2 / T3 / T4 的间隔是「轮」，不是秒。** 换算成时间要乘上实际周期 `P`，
# 而 `P` 现在还没定（周期采集未启用，§2.5 的 60/90/180 三个候选）——
# 所以这里写轮数，**在 `P` 定下来之前不要把它当秒数承诺**。
#
# **错开靠 `switch_id` 取模**：同一档里每台设备的采集轮次相差 `switch_id % N`，
# 于是每轮只有约 `总台数 / N` 台需要采那一档，不会出现「所有设备同时到点」的一轮。
SIDE_TIERS: tuple[tuple[str, int, tuple[str, ...]], ...] = (
    ("T0", 1, ("if_name", "if_admin", "if_oper")),
    ("T1", 5, ("if_descr", "if_alias")),
    ("T2", 10, ("arp_phys", "arp_net", "arp_type")),
    ("T3", 20, ("lldp_rem_4", "lldp_rem_5", "lldp_rem_7", "lldp_rem_8",
                "lldp_rem_9", "lldp_loc_3")),
    ("T4", 60, ("pvid_qbridge", "bridge_ifindex", "ent_class", "ent_serial",
                "ent_contained_in")),
)

# 分档覆盖的列必须与 `SIDE_COLUMNS` 完全一致，少一列多一列都要在这里暴露。
_TIER_COLUMN_NAMES = tuple(name for _label, _every, names in SIDE_TIERS for name in names)
_MISSING_FROM_TIERS = tuple(
    name for name, _base in SIDE_COLUMNS if name not in _TIER_COLUMN_NAMES
)
_UNKNOWN_IN_TIERS = tuple(
    name for name in _TIER_COLUMN_NAMES
    if name not in {item[0] for item in SIDE_COLUMNS}
)
if _MISSING_FROM_TIERS or _UNKNOWN_IN_TIERS:  # pragma: no cover —— 导入期即失败
    raise RuntimeError(
        f"旁路列分档与 SIDE_COLUMNS 不一致：未分档 {_MISSING_FROM_TIERS}；"
        f"分档里没有 {_UNKNOWN_IN_TIERS}"
    )


def tiers_due(round_no: int, switch_id: int,
              tiers: tuple[tuple[str, int, tuple[str, ...]], ...] = SIDE_TIERS) -> tuple[str, ...]:
    """本轮这台设备要采哪几档。

    `round_no` 是**全局单调递增的轮次号**（从 0 开始），`switch_id` 是设备编号。

    判定式 `round_no % every == switch_id % every`：同一档里每台设备的采集轮次
    **恰好错开 `switch_id % every`**，于是每轮只有约 `总台数 / every` 台要采那一档。

    **T0 的 `every=1` 对所有设备都成立**（`x % 1 == 0` 恒真）——判定必需的列永远每轮采。
    """
    out: list[str] = []
    for _label, every, _names in tiers:
        if every <= 1:
            out.append(_label)
        elif round_no % every == switch_id % every:
            out.append(_label)
    return tuple(out)


def columns_for_tiers(tier_names: tuple[str, ...],
                       tiers: tuple[tuple[str, int, tuple[str, ...]], ...] = SIDE_TIERS
                       ) -> tuple[tuple[str, str], ...]:
    """档位 → 本轮要走的列（`(name, base)`）。

    **保持 `SIDE_COLUMNS` 的原顺序**：列的顺序不影响语义，但固定下来之后
    逐列计时的可比性才好（同一台设备两次采样的列序一致）。
    """
    wanted = set()
    for label, _every, names in tiers:
        if label in tier_names:
            wanted.update(names)
    return tuple(item for item in SIDE_COLUMNS if item[0] in wanted)


async def _walk_side(credentials: dict, walk_fn, columns=SIDE_COLUMNS) -> dict:
    from netpulse.mac_probe import _userdata
    from netpulse.snmp_walk import open_engine, supports_engine

    userdata = _userdata(credentials)
    blob = {}
    # **整轮共用一个 SnmpEngine（2026-11-04，容量第 1 步）**：`walk_fn` 接受
    # `engine=` 才开——单测里的假 walk 不接受，硬塞会 TypeError。
    # 实测 19 列 24.84 → 7.11 秒（3.49×），逐列行数不变。
    with open_engine(supports_engine(walk_fn)) as engine:
        extra = {"engine": engine} if engine is not None else {}
        for name, base in columns:
            sink: list[tuple[str, object]] = []

            def capture(oid, value, sink=sink):
                sink.append((str(oid), value))

            try:
                _rows, report = await walk_fn(
                    credentials, userdata, base, method="bulk", row_sink=capture,
                    **extra,
                )
            except Exception as exc:  # noqa: BLE001
                blob[name] = {
                    "oid_base": base, "completed": False, "stop_reason": "error",
                    "error": f"{type(exc).__name__}: {exc}", "values": [],
                }
                continue
            blob[name] = {
                "oid_base": base,
                "completed": bool(report.get("completed")),
                "stop_reason": report.get("stop_reason"),
                # §30.28：跨列事件数随采集结果上报（V7 §4.3.3 早有承诺，旧实现没带）。
                "crossed_mid_walk": int(report.get("crossed_mid_walk") or 0),
                "values": [{"oid": oid, **encode_varbind(value)} for oid, value in sink],
            }
    return blob


def walk_side_columns(credentials: dict, walk_fn=None, columns=None) -> dict:
    """一次事件循环里按列走完旁路表。每列自己开关 SnmpEngine。

    `columns` 是本轮要走的列（`(name, base)`）；**不给就是全部**。
    降频时少走的列**不会出现在 blob 里**——解析层把「列不在 blob 里」与
    「列在 blob 里但残了」当成同一件事（`ColumnIncomplete`），
    于是**旧值保留**，这正是降频要的行为（§4.3.3「残表不能当整表写进库」）。
    """
    import asyncio

    from netpulse.snmp_walk import walk_column

    return asyncio.run(
        _walk_side(credentials, walk_fn or walk_column,
                   SIDE_COLUMNS if columns is None else columns)
    )


def walk_lldp_link(credentials: dict, walk_fn=None) -> dict:
    """只走接口名和 LLDP，用来把邻居补到端口上。"""
    import asyncio

    from netpulse.snmp_walk import walk_column

    return asyncio.run(_walk_side(credentials, walk_fn or walk_column, LLDP_LINK_COLUMNS))
