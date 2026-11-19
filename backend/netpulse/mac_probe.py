"""MAC 采集路径、设备型号与设备名称的探测实现。见 V7 §4.3.1 / §4.3.2。

三级判据，按顺序试，先标准后私有、最后才占 SSH：

  1. Q-BRIDGE 的 dot1qTpFdbPort                -> 'snmp'
  2. 华为私有 hwdbDynFdbTable（HUAWEI-L2MAM-MIB）-> 'snmp_l2mam'
  3. Netmiko 的 display mac-address              -> 'cli'
  4. 都不通                                      -> 'unknown'

前两级都要求**有行**。0 行不算通过——现场 V200R010 的 Q-BRIDGE 恒 0 行，
但 FDB 实际有 416 条，走第 2 级就能拿到。

同一趟读系统组三个标量：**型号**取 sysDescr 第一行、**名称**取 sysName、
**厂商**取 sysObjectID。它们同属 `system` 组（`mib-2 1` = `1.3.6.1.2.1.1`，
叶名见 vendor/mibs/huawei/RFC1213-MIB），一次 GET 就够，不用三个请求。

与采集的区别：探测只回答「走哪条路」「这台是什么型号」「设备自己叫什么」，
不结算、不碰 miss_rounds、不刷 last_collect_time，返回的 MAC 明细一律不落库、不回传。

索引布局见 vendor/mibs/README.md。凭证只在本模块内解密使用。
"""

from __future__ import annotations

import asyncio
import re

from netpulse.checks import (
    BRIDGE_FDB_PORT,
    ENT_PHYS_CLASS,
    ENT_PHYS_CONTAINED_IN,
    ENT_PHYS_SERIAL,
    FUTUREMATRIX_ENTERPRISE,
    HUAWEI_L2MAM_ENTERPRISE,
    L2MAM_DYN_FDB_PORT,
    L2MAM_FDB_PORTS,
    L2MAM_INDEX_MIN_SEGMENTS,
    L2MAM_VLAN_MAX,
    MAC_SOURCE_UNKNOWN,
    QBRIDGE_FDB_PORT,
    STANDARD_FDB_FALLBACK,
)

# 华为产品线涉及的企业号根。**与 checks.L2MAM_FDB_PORTS 用同一份事实**，
# 避免「判据认两个根、厂商标签只认一个」这种自相矛盾。
HUAWEI_ENTERPRISE_ROOTS = (HUAWEI_L2MAM_ENTERPRISE, FUTUREMATRIX_ENTERPRISE)
from netpulse.snmp_source import CollectionNotReady

# 标准表：只判有没有行，不关心每行内容。**OID 的唯一真源在 checks.py。**
#
# 这里原先写死的是 `1.3.6.1.2.1.17.5.1.4.1.2`，**是个错值**：按 BRIDGE-MIB
# 原文 `dot1dStatic OBJECT IDENTIFIER ::= { dot1dBridge 5 }`，`.17.5` 是
# dot1dStatic 子树，而 qBridgeMIB 是 `.17.7`——这个 OID 根本不存在，
# GETNEXT 一跳就出前缀，于是**恒判 0 行**，第 1 级形同虚设。
#
# **它没有改变现网任何一台设备的结论**：用原文真身 `.17.7.1.2.2.1.2` 复核，
# 四台实测同样 0 行（Q-BRIDGE 在这批固件上确实没实现 FDB 列）。所以修它
# 不是为了立刻改行为，是为了不留一个「标着 dot1qTpFdbPort、指着 dot1dStatic」
# 的常量——**错常量在没人复核的那天就会变成错结论**，这轮已经因为同款错误
# 把「设备没这张表」写进过 V7。见 §4.3.1 与 tests 的
# test_standard_fdb_oids_derive_from_mib。
QBRIDGE_FDB = QBRIDGE_FDB_PORT

# SNMPv2-MIB 的系统组，三个标量同一趟读。sysDescr 自带型号与 VRP 版本，
# 一个 GET 就够，不用 walk。sysName 是设备自报的管理名，登记时用它回填名称。
SYSDESCR = "1.3.6.1.2.1.1.1.0"
SYSOBJECTID = "1.3.6.1.2.1.1.2.0"
SYSNAME = "1.3.6.1.2.1.1.5.0"
# 一次读这三个。顺序与 _read_identity 的返回值下标无关——那边按下标取。
SYSTEM_GROUP = (SYSDESCR, SYSOBJECTID, SYSNAME)

# ENTITY-MIB（RFC 4133）的整机序列号三列。OID 的唯一真源在 checks.py；
# 列名与 collect_columns.SIDE_COLUMNS 的 ent_* 一致，parse_entity_serial
# 按这套键名解析——探测与旁路列两条路径共用同一份判据。
ENTITY_COLUMNS = (
    ("ent_class", ENT_PHYS_CLASS),
    ("ent_serial", ENT_PHYS_SERIAL),
    ("ent_contained_in", ENT_PHYS_CONTAINED_IN),
)

# 探测每张表的行数上限。超过这个数只说明「有数据」，不必走完。
ROW_BUDGET = 8

# 批量登记时**单台**探测的总时限（秒）。见 probe_fast。
#
# 批量探测里**单台**的时间上限（秒）。
#
# **这个数是从真机实测反推出来的，不是拍脑袋定的。**
# 2026-10-13 现场 8 台并发实测（192.127.241.1 / .13 / .26 / .50-.55 / .60）：
#
#   snmp_l2mam 设备（现场 90%）   0.3–0.6 秒（单台串行实测）
#   cli 设备（.50 .51 .52 .55）   **59 秒**（并发 4 的墙钟，含 13.5 秒 SNMP 判据 + SSH）
#   不通的设备（.1 / .13）        **40 秒**
#
# **曾经写成 8 秒是个错误**，理由当时是「snmp_l2mam 占 90%，0.3~0.6 秒绰绰有余，
# CLI 那 9.5% 漏掉以后单独补登记」——那是把一个**没有验证过的取舍当成了既成事实**，
# 而且那个取舍的方向本身就错了。后果是现场 192.127.241.50-.60 整段（全是 CLI 设备）
# 在批量登记时**一台都进不去**，界面报「SNMP 与 SSH 都进不去」，
# **而同一台单独登记完全正常**。同一个地址两条路径给出相反的结论，
# 这比慢得多得多：**漏判会让运维以为那台设备不存在。**
#
# 60 秒的来历：cli 设备实测 59 秒，向上留一点余量。**宁可慢也不漏。**
#
# 附一条教训：上一轮量「单台 1.3 秒」时用的是 192.0.2.x，那是**无路由地址、
# 秒回 ICMP**，不代表真实网段。真实网段里不通的设备要 13.5 秒（三级 SNMP，retries=0）。
# **基准样本选错，整条估算跟着错。**
BATCH_PROBE_BUDGET = 60.0

# 批量探测**不重试**（retries=0），单台探测保持 retries=1。
#
# 实测数据（192.127.241.13，一台不通的真实设备）：三级 SNMP 判据
#   retries=1：8.9 + 8.1 + 8.1 = **25.0 秒**
#   retries=0：4.5 + 4.5 + 4.5 = **13.5 秒**（快 1.85 倍）
# 批量里绝大多数地址本来就没有设备，第二个包换不来任何结论，只是让等待翻倍。
# **代价**：瞬时丢包会被判成「不可达」，那台被跳过不进台账——而它本来也不进。
# **单台保持重试**：那里「不可达」是要明确报给运维的结论，重试能挡掉假阴性。
BATCH_PROBE_RETRIES = 0
SINGLE_PROBE_RETRIES = 1

_MAC_HYPHEN = re.compile(r"^\s*([0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4})\s+(\d+)\S*\s+(\S+)")

# 固件版本号，形如 V200R010C00SPC600 / V100R006C05。
# 只认 V + 三位数字 + R + 三位数字 开头，避免把 "Version 5.170" 里的 Version 误当版本。
_FIRMWARE = re.compile(r"V(\d{3})R(\d{3})[A-Za-z0-9]*")

# sysName 是 DisplayString(0..255)，里面可以有任何字节，不像 sysDescr 那样被 MIB 限定为
# 可打印 ASCII（RFC1213 只对 sysDescr 提了这条要求）。控制字符落进 switches.name 会
# 在界面表格、审计日志和后续的导出里到处显示成乱码，也没法拿去做检索。
# 只清控制字符，不动可见字符——中文名字是现场真实存在的，不当成垃圾过滤掉。
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def parse_sysdescr(text: str) -> tuple[str | None, str | None]:
    """从 sysDescr 原文抽出 (型号, 固件版本)。

    **型号取第一行**，不是靠正则去全文搜。现场三台真机实测，第一行就是完整型号：

        S5720-52P-LI-AC
        S2700-18TP-EI-AC
        S5735S-S24T4X-XA

    后两行是平台名与版权行，第三行才带固件版本：

        S5720-52P-LI-AC \r\n
        Huawei Versatile Routing Platform Software \r\n
        VRP (R) software,Version 5.170 (S5720 V200R010C00SPC600) \r\n
        Copyright (C) 2007 Huawei Technologies Co., Ltd.

    **为什么不写成一条正则去匹配型号**：型号串在不同产品线上形态差异大（S5720-52P-LI-AC
    带连字符、S5735S-S24T4X-XA 更长），正则很容易在某一款上漏掉或多吃。而第一行是设备
    自己报的身份，三台都成立，是当前证据里最稳的一条。

    固件版本用 V<三位>R<三位> 的形状去全文找，认不出就返回 None，**不要猜**。

    返回 (None, None) 表示这台没给出可用的型号。调用方据此保持原值不动，
    **不用空串覆盖已有型号**——覆盖掉之后就没法判断是「没读到」还是「真被清空了」。
    """
    if not text:
        return None, None
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    model = lines[0] if lines else None
    # 第一行要是长得不像型号（例如 agent 回了句错误信息），宁可不要
    if model and len(model) > 100:
        model = None
    firmware = None
    m = _FIRMWARE.search(text)
    if m:
        firmware = m.group(0)
    return model, firmware


def parse_sysname(text: str) -> str | None:
    """把 sysName 清成一条能存进 switches.name 的字符串。

    **只清控制字符和首尾空白，不截断到 CHAR_CAP。** 截断交给调用方做并让它
    知道截了——这里悄悄截掉，后面就没法区分「设备就报这么长」和「我们自己砍的」。

    返回 None 表示这条 sysName 不可用（空串或清完只剩空白）。调用方据此
    改用 IP 兜底，**不要拿空串去覆盖已有名称**。
    """
    if not text:
        return None
    cleaned = _CONTROL.sub("", str(text)).strip()
    return cleaned or None


def is_huawei(vendor_oid: str | None) -> bool:
    """sysObjectID 是否落在**华为产品线**的企业号子树里。

    **两个根都算（2026-10-13 修正）**：华为智选 FutureMatrix 的 S5735S-L 系列
    产品线属于华为（华为认证、经华为渠道销售、官方文档挂在 support.huawei.com），
    但设备上报 `1.3.6.1.4.1.56813`。原先只认 2011，会把现场 52 台标成「非华为」——
    **界面上挂一个错误的标签，比没有标签更糟**。

    **它仍然只是提示，不是纳管判据**：认到这两个根只说明设备属这条产品线，
    而同一根下还有路由器、防火墙与光模块；真正决定能不能纳管的是 FDB 三级判据。

    根从 checks 导入而不是在这里再定义一遍——**两份事实必然走散**。
    """
    if not vendor_oid:
        return False
    oid = str(vendor_oid).strip().lstrip(".")
    return any(oid.startswith(root) for root in HUAWEI_ENTERPRISE_ROOTS)


async def _get_scalars(credentials: dict, oids, timeout: float = 4, retries: int = 1,
                       port: int = 161) -> dict[str, str]:
    """一次 GET 取多个标量，按**请求顺序**回成 dict。取不到的项不出现在字典里。

    **按位置对齐，不按回包的 OID 反查。** RFC 3416 §4.2.1：agent 无法提供某个
    varbind 时，原样回一个同 OID + `noSuchObject`/`noSuchInstance`/`endOfMibView`
    的项，所以回包与请求等长且下标一一对应。反查 OID 反而会踩两个坑：
    字符串形式的前导点大小写在 agent 之间不统一，以及 PySNMP 的 ObjectIdentity
    格式化后未必与请求里写的字面量相同。

    **必须剔掉三种无效值。** 直接 `str(value)` 会拿到字面量 `"NoSuchObject"`，
    而它会被当成一台设备的型号或名称存进库——设备不提供 sysName 是常见的
    （有些老固件只配了 sysDescr），存进去之后台账上就出现一个叫
    `NoSuchObject` 的交换机，而且再也分不清它是设备报的还是我们自己造的。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, get_cmd,
    )
    from pysnmp.proto import rfc1905

    engine = SnmpEngine()
    values: dict[str, str] = {}
    try:
        target = await UdpTransportTarget.create(
            (credentials["ip_address"], port), timeout=timeout, retries=retries)
        err_indication, err_status, _i, varbinds = await asyncio.wait_for(
            get_cmd(engine, _userdata(credentials), target, ContextData(),
                    *[ObjectType(ObjectIdentity(oid)) for oid in oids]),
            # **余量按 timeout 等比给，不要写死 +4。** 写死 +4 时，
            # 批量快路径传进来的 1~2 秒预算会被这个常数放大成 5~6 秒，
            # 「逐级递减传预算」就白做了——总时限仍是满的。
            timeout=timeout * (retries + 1) + max(1.0, timeout))
        if err_indication or err_status or not varbinds:
            return {}
        for index, oid in enumerate(oids):
            if index >= len(varbinds):
                break
            value = varbinds[index][1]
            if isinstance(value, (rfc1905.NoSuchObject, rfc1905.NoSuchInstance,
                                  rfc1905.EndOfMibView)):
                continue
            text = str(value)
            if text:
                values[oid] = text
        return values
    except (asyncio.TimeoutError, Exception):  # noqa: B014
        return {}
    finally:
        engine.close_dispatcher()


async def _read_serial(credentials: dict, timeout: float, retries: int) -> str | None:
    """walk ENTITY-MIB 三列读整机序列号（chassis 行判据，见 collect_columns.parse_entity_serial）。

    预算按传入的 `timeout` 切给三列：每列 `snmp_timeout = max(1.0, timeout / 3)`，
    正常设备每列一两个包（几十毫秒级，2026-10-21 真机实测），只有不响应 ENTITY
    子树的设备才会把这份预算耗完。

    **外层 `walk_column` 的 `timeout` 必须严格大于传输层最坏预算**
    （`snmp_timeout × (1+retries)`，这里取 `per_col×(retries+1) + 1.0`）——
    同值时外层 `wait_for` 会先掐断，**`retries=1` 的重试一次都发不出去**：
    2026-10-22 实测两处同款（S2700 .21 的 `ent_contained_in` 首包一丢就记
    `单包超过 1.34s 未返回`、`requests` 的重试没发生；诊断探针 4.0==4.0 时
    `requests=0`）。掐掉的另一个代价是 `stop_reason` 语义：外层掐记 `timeout`、
    传输层无响应记 `error`（V7「两个超时层级」一节），同值会让本该是 `error`
    的瞬时丢包错报成 `timeout`。放大外层不改传输层单包时长，`retries=0` 的
    批量路径单包等待不变（传输层自己超时返回 `errorIndication`，不会等外层）。

    **单轮 timeout 是瞬时态，不是该台的能力结论**：3172（V200R022）2026-10-21
    四列全 `timeout`，2026-10-22 复测同一台、同参数（GETBULK rep=64）0.06s 返回
    64 行并当场落库 `3G2490033536`。所以这里对超时不做任何「这台不支持」的
    记忆化，下一轮照常重试——判据见 V7 §4.3.1「四种取不到」第 ① 条。

    **尽力而为**：列残、空表、无 chassis 行、任何异常都返回 `None`——
    调用方保持库中原值不动，不拿 `None` 覆盖。序列号读不到**不改变探测结论**。
    """
    from netpulse.collect_columns import encode_varbind, parse_entity_serial
    from netpulse.snmp_walk import walk_column

    per_col = max(1.0, timeout / 3)
    try:
        userdata = _userdata(credentials)
        blob: dict = {}
        for name, base in ENTITY_COLUMNS:
            sink: list[tuple[str, object]] = []

            def capture(oid, value, sink=sink):
                sink.append((str(oid), value))

            _rows, report = await walk_column(
                credentials, userdata, base, method="bulk",
                # 外层 > 传输最坏预算，让 snmp_retries 真正发得出去（见 docstring）
                timeout=per_col * (retries + 1) + 1.0,
                snmp_timeout=per_col, snmp_retries=retries,
                row_sink=capture,
            )
            blob[name] = {
                "oid_base": base,
                "completed": bool(report.get("completed")),
                "stop_reason": report.get("stop_reason"),
                # §30.28：跨列事件数随采集结果上报（V7 §4.3.3 早有承诺，旧实现没带）。
                "crossed_mid_walk": int(report.get("crossed_mid_walk") or 0),
                "values": [{"oid": oid, **encode_varbind(value)} for oid, value in sink],
            }
        return parse_entity_serial(blob)
    except Exception:  # noqa: BLE001 —— 序列号不挡探测主链路
        return None


async def _read_identity(credentials: dict, timeout: float = 4,
                         retries: int = SINGLE_PROBE_RETRIES) -> dict:
    """一次 GET 读回系统组三个标量，外加 walk ENTITY-MIB 三列读整机序列号。
    返回 {sys_name, model, firmware, vendor_oid, serial}。

    型号与名称是**两件独立的事**：有的设备报得出型号但不配 sysName
    （sysName 是可写项，默认可以为空），也有反来的。所以清洗分开做，
    不用对方的空值去连带对方。

    `timeout` 是给批量快路径用的，批量那边传进来的往往是**剩余预算**而不是 4 秒。
    `retries` 同 `_has_rows`：批量 0、单台 1。序列号的三列 walk 共用这份预算，
    读不到返回 None（`_read_serial`），不影响其余四件的结论。
    """
    raw = await _get_scalars(credentials, SYSTEM_GROUP, timeout=timeout, retries=retries)
    model, firmware = parse_sysdescr(raw.get(SYSDESCR, ""))
    serial = await _read_serial(credentials, timeout=timeout, retries=retries)
    return {
        "sys_name": parse_sysname(raw.get(SYSNAME, "")),
        "model": model,
        "firmware": firmware,
        "vendor_oid": (raw.get(SYSOBJECTID) or None),
        "serial": serial,
    }


def _userdata(credentials: dict):
    """把解密后的档案组装成 PySNMP 的 USM 凭据。"""
    import pysnmp.hlapi.v3arch.asyncio as hl
    from pysnmp.hlapi.v3arch.asyncio import CommunityData, UsmUserData

    auth_map = {"MD5": "usmHMACMD5AuthProtocol", "SHA": "usmHMACSHAAuthProtocol"}
    priv_map = {
        "DES": "usmDESPrivProtocol", "3DES": "usm3DESEDEPrivProtocol",
        "AES-128": "usmAesCfb128Protocol", "AES-192": "usmAesCfb192Protocol",
        "AES-256": "usmAesCfb256Protocol",
    }
    if credentials.get("snmp_version") != "v3":
        return CommunityData(credentials.get("community") or "", mpModel=1)
    return UsmUserData(
        credentials.get("v3_user") or "",
        authKey=credentials.get("auth_key") or "",
        privKey=credentials.get("priv_key") or "",
        authProtocol=getattr(hl, auth_map[credentials["auth_protocol"]]),
        privProtocol=getattr(hl, priv_map[credentials["priv_protocol"]]),
    )


async def _has_rows(credentials: dict, base: str, port: int = 161,
                    timeout: float = 4, retries: int = SINGLE_PROBE_RETRIES) -> bool:
    """GETNEXT 走几步，看这张表有没有行。不读内容、不缓存。

    `timeout` 同 `_get_scalars`：批量快路径传的是**剩余预算**。
    `retries` 批量传 0、单台传 1，见 BATCH_PROBE_RETRIES 的说明。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )

    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create(
            (credentials["ip_address"], port), timeout=timeout, retries=retries)
        ctx = ContextData()
        creds = _userdata(credentials)
        cursor = base
        for _ in range(ROW_BUDGET):
            try:
                err_indication, err_status, _i, varbinds = await asyncio.wait_for(
                    next_cmd(engine, creds, target, ctx,
                             ObjectType(ObjectIdentity(cursor))),
                    # 同上：余量随 timeout 走，不写死 8 秒
                    timeout=timeout * 2)
            except asyncio.TimeoutError:
                return False
            if err_indication or err_status:
                return False
            oid = str(varbinds[0][0])
            if not oid.startswith(base + "."):
                return False
            return True  # 有一行就够了
        return False
    finally:
        engine.close_dispatcher()


def _decode_l2mam_index(index_tail: str):
    """把 hwdbDynFdbTable 的索引解成 (mac, vlan, vsi_name)。

    布局是 [MAC 6 字节][VLAN][VSI 名长度][VSI 名各字节]，**段数随 VSI 名长度变化**：

        9 段 = MAC6 + VLAN + 1 + '0'    VSI 名为单字符 '0'（V200 实测）
        8 段 = MAC6 + VLAN + 0          VSI 名为空        （V600 YunShan 实测）

    通用式是 `8 + VSI 名长度`，所以**不能写死段数**。写死成 9 的后果很隐蔽：
    表明明有 192 行，解码后却一条都不剩，于是「有数据」被误判成「空表」——
    而 §4.3 的空表语义会把空表当成「这台交换机没有 MAC」，进而把在线终端打成离线。

    MAC 不带长度前缀——agent 直接把 6 个字节写成 6 个子标识符。

    **VLAN 那一段按 0..4094 判，不是 0..255（2026-10-13 修正）。**
    原来用 0..255 卡是错的：VLAN ID 是 12 位字段，现场 `.26` 实测出现 VLAN 300，
    于是**这些行被静默丢弃**——该设备 424 行里丢了 46 行（10.8%），
    而 §4.3 的空表/少表语义会把「少读」当成「设备上的 MAC 就是这些」，
    指向它们的台账行会被按 §4.5 推进 miss_rounds，**把在线终端打成离线**。
    丢弃是**静默**的：不报错、不计数、结果里也看不出来，**与设备真的少报
    在现象上完全无法区分**——这正是 AGENTS.md 那条 must 要防的情况。
    """
    parts = index_tail.split(".")
    if len(parts) < L2MAM_INDEX_MIN_SEGMENTS:
        return None
    if not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts[:6]):
        return None
    # VLAN 单独判：它不是一字节字段。
    if not parts[6].isdigit() or not 0 <= int(parts[6]) <= L2MAM_VLAN_MAX:
        return None
    mac = ":".join(f"{int(p):02x}" for p in parts[:6])
    vlan = int(parts[6])
    try:
        length = int(parts[7])
        # 长度段自己占 1 段，后面还要跟 length 个字节。少了就是索引被截断了。
        if len(parts) < 8 + length:
            return None
        vsi = "".join(chr(int(c)) for c in parts[8:8 + length])
    except (ValueError, IndexError):
        return None
    return mac, vlan, vsi


async def _l2mam_rows(credentials: dict):
    """走 hwdbDynFdbTable 的第 4 列，产出 (mac, vlan, port_ifindex)。

    第 1 列 hwDynFdbMac 是 not-accessible 的索引对象，agent 不供，
    所以索引必须从可访问的列反推——见 vendor/mibs/README.md 的三个坑。
    """
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )

    engine = SnmpEngine()
    rows = []
    try:
        target = await UdpTransportTarget.create(
            (credentials["ip_address"], 161), timeout=4, retries=1)
        ctx = ContextData()
        creds = _userdata(credentials)
        cursor = L2MAM_DYN_FDB_PORT
        while len(rows) < 20000:
            try:
                err_indication, err_status, _i, varbinds = await asyncio.wait_for(
                    next_cmd(engine, creds, target, ctx,
                             ObjectType(ObjectIdentity(cursor))), timeout=10)
            except asyncio.TimeoutError:
                break
            if err_indication or err_status:
                break
            oid = str(varbinds[0][0])
            if not oid.startswith(L2MAM_DYN_FDB_PORT + "."):
                break
            decoded = _decode_l2mam_index(oid[len(L2MAM_DYN_FDB_PORT) + 1:])
            if decoded:
                rows.append(decoded + (int(str(varbinds[0][1])),))
            cursor = oid
    finally:
        engine.close_dispatcher()
    return rows


# VTY 登录横幅的行首。**必须按整行前缀去掉**：`Info:` 那行行首没有空格，
# 按前导空格匹配会漏掉，漏掉后 ntc 模板把横幅当表头，整份输出解析失败。
CLI_BANNER_PREFIXES = (
    "Info: The max number of VTY",
    "of current VTY users on line",
    "The current login time is",
)


def strip_cli_banner(raw: str) -> str:
    keep = [ln for ln in (raw or "").splitlines()
            if not ln.strip().startswith(CLI_BANNER_PREFIXES)]
    return "\n".join(keep).strip()


def read_mac_text(credentials: dict, *, conn_timeout: int = 15,
                  read_timeout: int = 45) -> str:
    """经 Netmiko 取一次 `display mac-address` 原文。**只读，不发任何配置命令。**

    **一份实现**：探测的 `_cli_has_rows` 与采集的 CLI 回退都走这里，免得两处各写
    一遍 Netmiko 参数与去横幅——两处一旦分叉，就会出现「探测说有行、采集解析失败」
    这种最难查的差异。

    走 Netmiko 而不是裸 paramiko：VRP 会分页，裸 exec_command 会在几十行后
    打出 `---- More ----`，模板直接抛 TextFSMError。见 V7 §4.3。

    失败抛 `CollectionFailed`：连不上 / 读不回记 `cli_connect`，读回空串记 `cli_parse`。
    两者在 `FAILURE_TO_TERMINAL` 里都归 `failure`，但**原因要分开**——连不上是网络或
    凭证问题，空输出是设备或模板问题，混成一个查不出方向。
    """
    from netmiko import ConnectHandler

    from netpulse.snmp_source import CollectionFailed

    if not credentials.get("ssh_username") or not credentials.get("ssh_password"):
        raise CollectionFailed("cli_connect", "SSH 凭证缺失")
    try:
        conn = ConnectHandler(
            device_type="huawei_vrp",
            host=credentials["ip_address"],
            port=int(credentials.get("ssh_port") or 22),
            username=credentials["ssh_username"],
            password=credentials["ssh_password"],
            conn_timeout=conn_timeout, timeout=30, fast_cli=False,
        )
    except Exception as exc:                       # noqa: BLE001
        raise CollectionFailed("cli_connect", f"{type(exc).__name__}: {exc}") from exc
    try:
        raw = conn.send_command("display mac-address", read_timeout=read_timeout)
    except Exception as exc:                       # noqa: BLE001
        raise CollectionFailed("cli_connect", f"{type(exc).__name__}: {exc}") from exc
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass
    text = strip_cli_banner(raw)
    if not text:
        raise CollectionFailed("cli_parse", "display mac-address 读回空输出")
    return text


def _cli_has_rows(credentials: dict, conn_timeout: int = 15,
                  read_timeout: int = 40) -> bool:
    """探测用：能不能从 CLI 读出至少一行。**失败一律当作没有**，不抛。"""
    from ntc_templates.parse import parse_output

    try:
        text = read_mac_text(credentials, conn_timeout=conn_timeout,
                             read_timeout=read_timeout)
        return len(parse_output(platform="huawei_vrp",
                                command="display mac-address", data=text)) > 0
    except Exception:                              # noqa: BLE001
        return False


async def _any_l2mam_fdb(credentials: dict, timeout: float = 4,
                        retries: int = SINGLE_PROBE_RETRIES) -> tuple[str, bool]:
    """两棵私有子树依次试，返回 (命中的 OID 前缀, 是否有行)。

    **为什么两棵都要试，而不是按 sysObjectID 选一棵**：实测两棵树在设备上互斥
    （`.51` 只有 56813 有行、`.26` 只有 2011 有行），所以「按 sysObjectID 选」
    在这两个样本上也对。但那是**两点拟合**，不是规律——sysObjectID 是设备**自报**的，
    OEM 固件的 sysObjectID 未必与它实现 MIB 的企业号一致（这正是本例的情况：
    产品线是华为的，sysObjectID 却是 FutureMatrix 的）。**按实测把两棵都试一遍，
    代价是每台多一次 GETNEXT（不通时约 1 个包），换来的是不依赖那个假设。**
    """
    for oid in L2MAM_FDB_PORTS:
        if await _has_rows(credentials, oid, timeout=timeout, retries=retries):
            return oid, True
    return L2MAM_FDB_PORTS[0], False


async def _probe_async(credentials: dict) -> dict:
    # 身份先取。系统组三个标量同属一棵子树，一次 GET 就够，取不到也不影响下面。
    identity = await _read_identity(credentials)

    # 第 1 级：标准 Q-BRIDGE
    if await _has_rows(credentials, QBRIDGE_FDB):
        return {"mac_source": "snmp", **identity}
    # 第 2 级：私有 hwdbDynFdbTable（仍不占 SSH）。**两棵企业号子树都试**，
    # 见 _any_l2mam_fdb 的说明。
    _hit, found = await _any_l2mam_fdb(credentials)
    if found:
        return {"mac_source": "snmp_l2mam", **identity}
    # 第 2.5 级：标准 BRIDGE-MIB 兜底（**仍不占 SSH**）。两棵私有子树都试过
    # 还没有行，只说明**我们不认识这台设备的企业号**，不说明它读不到 FDB——
    # 企业号不认识不该直接退到 CLI：CLI 一次要一个 SSH 会话（§2.2 的 K_i），
    # 而且非华为固件的 ntc-templates 根本解析不了。标准表与厂商无关，
    # 实测华为 2011 / 智选 56813 / S2700 / YunShan V600 四代四款全部有行。
    if await _has_rows(credentials, STANDARD_FDB_FALLBACK):
        return {"mac_source": "snmp", **identity}
    # 第 3 级：CLI（占一次 SSH）
    if _cli_has_rows(credentials):
        return {"mac_source": "cli", **identity}
    # 三条都不通。身份照样有效——「这台是什么型号」和「MAC 走哪条路」是两件事，
    # 不能因为 FDB 一条都读不到就把型号也一起丢掉。
    return {"mac_source": MAC_SOURCE_UNKNOWN, **identity}


async def _probe_async_fast(credentials: dict, deadline: float,
                           retries: int = BATCH_PROBE_RETRIES) -> dict:
    """批量登记用的快路径：**整台探测共享一个总时限**，逐级递减传下去。

    为什么需要它（2026-10-13 实测）：完整判据对一个**不通**的地址要等满
    sysDescr(12s) → Q-BRIDGE(8s) → L2MAM(8s) → SSH(15s)，实测 **25.7 秒（无 SSH 档案）
    / 40.3 秒（有 SSH 档案）**。一段 127 个地址的网段里绝大多数是空的，
    按 25~40 秒算，127 台 ÷ 并发 4 要 **13~21 分钟**——单个 HTTP 请求撑不到那么久，
    表现就是一句笼统的「请求失败」，且服务端其实**根本没有结论**。

    做法是把剩余时间当预算逐级传：还剩 2 秒就去试 L2MAM 只会白等 8 秒。
    **不通的地址越早判定为不可达越好**——它本来就不进台账，
    慢一点等来的结论和早一点等来的结论是同一个。
    """
    loop = asyncio.get_event_loop()

    def left() -> float:
        return deadline - loop.time()

    identity = await _read_identity(credentials, timeout=max(1.0, min(4.0, left())),
                                    retries=retries)

    remaining = left()
    if remaining <= 0:
        return {"mac_source": MAC_SOURCE_UNKNOWN, **identity}
    # 第 1、2 级：不占 SSH，按剩余时间给上限
    if await _has_rows(credentials, QBRIDGE_FDB, timeout=max(1.0, min(4.0, remaining)),
                       retries=retries):
        return {"mac_source": "snmp", **identity}
    remaining = left()
    if remaining <= 0:
        return {"mac_source": MAC_SOURCE_UNKNOWN, **identity}
    _hit, found = await _any_l2mam_fdb(credentials,
                                       timeout=max(1.0, min(4.0, remaining)),
                                       retries=retries)
    if found:
        return {"mac_source": "snmp_l2mam", **identity}
    # 第 2.5 级：标准 BRIDGE-MIB 兜底（**仍不占 SSH**）。理由见 _probe_async 的同级。
    # 预算在这里要重新看一眼：走到这一级说明前两级都没读到，多半是不认识的
    # 企业号，也可能整台不通——**不通的地址越早收手越好**，不能让它突破总时限。
    remaining = left()
    if remaining <= 0:
        return {"mac_source": MAC_SOURCE_UNKNOWN, **identity}
    if await _has_rows(credentials, STANDARD_FDB_FALLBACK,
                       timeout=max(1.0, min(4.0, remaining)), retries=retries):
        return {"mac_source": "snmp", **identity}
    # 第 3 级：CLI。**保留它**——现场 192.127.241.50-.60 整段、以及 320/362 都是
    # 只有走这条才读得到 FDB，去掉它们就纳管不了了（2026-10-13 用户确认不接受）。
    # 没有 SSH 凭证时直接不进这一级，省掉那 15 秒的连接超时。
    if not (credentials.get("ssh_username") and credentials.get("ssh_password")):
        return {"mac_source": MAC_SOURCE_UNKNOWN, **identity}
    remaining = left()
    if remaining <= 0:
        return {"mac_source": MAC_SOURCE_UNKNOWN, **identity}
    # **conn_timeout 用剩余时间，不设下限。** 原先写的是 `max(2, int(remaining))`，
    # 那个下限 2 秒会让这一级在预算只剩 1 秒时**突破总时限**——
    # 批量登记 128 台时，每一台都可能被这一级多偷走 2 秒。
    # 同时把 read_timeout 也按剩余时间收，SSH 会话本身也要有界：
    # `_cli_has_rows` 里 send_command 的 read_timeout 固定 40 秒，
    # 一台卡住的设备会把 60 秒预算吃掉大半。
    budget_left = max(1, int(remaining))
    if _cli_has_rows(credentials, conn_timeout=budget_left,
                     read_timeout=max(5, budget_left)):
        return {"mac_source": "cli", **identity}
    return {"mac_source": MAC_SOURCE_UNKNOWN, **identity}


def probe(switch_id: int, credentials: dict) -> dict:
    """同步入口。调用方在 Celery worker 里用它（Netmiko 是阻塞库）。

    返回 {"mac_source", "sys_name", "model", "firmware", "vendor_oid", "serial"}。
    sys_name / model / firmware / serial 认不出时是 None，**调用方要保持原值不动，
    不要拿 None 覆盖**。
    """
    if not credentials or not credentials.get("ip_address"):
        raise CollectionNotReady("没有可用凭证")
    return asyncio.run(_probe_async(credentials))


def probe_fast(credentials: dict, budget: float = BATCH_PROBE_BUDGET) -> dict:
    """批量登记专用：整台探测有总时限。见 _probe_async_fast 的理由。

    `budget` 是**这一台的上限秒数**（相对量），不是绝对时间戳。

    **这里踩过一个很隐蔽的坑**：最初写成 `asyncio.run(_probe_async_fast(credentials, budget))`
    ——把 60.0 这个**相对秒数**直接当成了**绝对 deadline** 传进去。而 `_probe_async_fast`
    里的 `left()` 是 `deadline - loop.time()`，`loop.time()` 在这台机器上是 1923302，
    于是 `left()` 恒为约 **-1923242**，**每一级都被 `remaining <= 0` 短路**，
    函数 0.1 秒就返回 `unknown`——CLI 那一级**一次都没被调用过**。
    现场表现是「批量说进不去、同一台单独登记却正常」。

    正确的换算在下面：`deadline = loop.time() + budget`。**单位不一致的量不要互相传。**
    """
    if not credentials or not credentials.get("ip_address"):
        raise CollectionNotReady("没有可用凭证")

    async def _run() -> dict:
        loop = asyncio.get_event_loop()
        # budget 是「还能花多少秒」，deadline 是「时间轴上的哪个点」——
        # 两者不是一个量纲，必须在这里换算一次。
        return await _probe_async_fast(credentials, loop.time() + budget)

    return asyncio.run(_run())
