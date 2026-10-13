"""MAC 采集路径与设备型号的探测实现。见 V7 §4.3.1 / §4.3.2。

三级判据，按顺序试，先标准后私有、最后才占 SSH：

  1. Q-BRIDGE 的 dot1qTpFdbPort                -> 'snmp'
  2. 华为私有 hwdbDynFdbTable（HUAWEI-L2MAM-MIB）-> 'snmp_l2mam'
  3. Netmiko 的 display mac-address              -> 'cli'
  4. 都不通                                      -> 'unknown'

前两级都要求**有行**。0 行不算通过——现场 V200R010 的 Q-BRIDGE 恒 0 行，
但 FDB 实际有 416 条，走第 2 级就能拿到。

同时读 sysDescr 补全型号。sysDescr 走 SNMP，不占 SSH，与第 1、2 级同一趟。

与采集的区别：探测只回答「走哪条路」和「这台是什么型号」，不结算、不碰
miss_rounds、不刷 last_collect_time，返回的 MAC 明细一律不落库、不回传。

索引布局见 vendor/mibs/README.md。凭证只在本模块内解密使用。
"""

from __future__ import annotations

import asyncio
import re

from netpulse.checks import (
    L2MAM_DYN_FDB_PORT,
    L2MAM_INDEX_MIN_SEGMENTS,
    MAC_SOURCE_UNKNOWN,
)
from netpulse.snmp_source import CollectionNotReady

# 标准表：只判有没有行，不关心每行内容
QBRIDGE_FDB = "1.3.6.1.2.1.17.5.1.4.1.2"

# SNMPv2-MIB 的系统组。sysDescr 自带型号与 VRP 版本，一个 GET 就够，不用 walk
SYSDESCR = "1.3.6.1.2.1.1.1.0"

# 探测每张表的行数上限。超过这个数只说明「有数据」，不必走完。
ROW_BUDGET = 8

_MAC_HYPHEN = re.compile(r"^\s*([0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4})\s+(\d+)\S*\s+(\S+)")

# 固件版本号，形如 V200R010C00SPC600 / V100R006C05。
# 只认 V + 三位数字 + R + 三位数字 开头，避免把 "Version 5.170" 里的 Version 误当版本。
_FIRMWARE = re.compile(r"V(\d{3})R(\d{3})[A-Za-z0-9]*")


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


async def _get_scalar(credentials: dict, oid: str, port: int = 161):
    """GET 单个标量。取不到返回 None，不抛——型号是补充信息，不该让整个探测失败。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, get_cmd,
    )

    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create(
            (credentials["ip_address"], port), timeout=4, retries=1)
        err_indication, err_status, _i, varbinds = await asyncio.wait_for(
            get_cmd(engine, _userdata(credentials), target, ContextData(),
                    ObjectType(ObjectIdentity(oid))), timeout=8)
        if err_indication or err_status or not varbinds:
            return None
        return str(varbinds[0][1])
    except (asyncio.TimeoutError, Exception):  # noqa: B014
        return None
    finally:
        engine.close_dispatcher()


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


async def _has_rows(credentials: dict, base: str, port: int = 161) -> bool:
    """GETNEXT 走几步，看这张表有没有行。不读内容、不缓存。"""
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, next_cmd,
    )

    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create(
            (credentials["ip_address"], port), timeout=4, retries=1)
        ctx = ContextData()
        creds = _userdata(credentials)
        cursor = base
        for _ in range(ROW_BUDGET):
            try:
                err_indication, err_status, _i, varbinds = await asyncio.wait_for(
                    next_cmd(engine, creds, target, ctx,
                             ObjectType(ObjectIdentity(cursor))), timeout=8)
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
    """
    parts = index_tail.split(".")
    if len(parts) < L2MAM_INDEX_MIN_SEGMENTS:
        return None
    if not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts[:7]):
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


def _cli_has_rows(credentials: dict) -> bool:
    """经 Netmiko 跑一次 display mac-address，用锁定版模板解析。

    走 Netmiko 而不是裸 paramiko：VRP 会分页，裸 exec_command 会在几十行后
    打出 `---- More ----`，模板直接抛 TextFSMError。见 V7 §4.3。
    """
    from netmiko import ConnectHandler
    from ntc_templates.parse import parse_output

    if not credentials.get("ssh_username") or not credentials.get("ssh_password"):
        return False
    try:
        conn = ConnectHandler(
            device_type="huawei_vrp",
            host=credentials["ip_address"],
            port=int(credentials.get("ssh_port") or 22),
            username=credentials["ssh_username"],
            password=credentials["ssh_password"],
            conn_timeout=15, timeout=30, fast_cli=False,
        )
    except Exception:
        return False
    try:
        raw = conn.send_command("display mac-address", read_timeout=40)
    except Exception:
        return False
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass
    # 去掉 VTY 登录横幅：第一行 Info: 行首没有空格，按前导空格匹配会漏
    keep = [ln for ln in raw.splitlines()
            if not ln.strip().startswith("Info: The max number of VTY")
            and not ln.strip().startswith("of current VTY users on line")
            and not ln.strip().startswith("The current login time is")]
    text = "\n".join(keep).strip()
    if not text:
        return False
    try:
        return len(parse_output(platform="huawei_vrp",
                                command="display mac-address", data=text)) > 0
    except Exception:
        return False


async def _probe_async(credentials: dict) -> dict:
    # 型号与固件先取。sysDescr 是标准 MIB 的系统组，和 MAC 表无关，取不到也不影响下面。
    model, firmware = parse_sysdescr(
        (await _get_scalar(credentials, SYSDESCR)) or "")

    # 第 1 级：标准 Q-BRIDGE
    if await _has_rows(credentials, QBRIDGE_FDB):
        return {"mac_source": "snmp", "model": model, "firmware": firmware}
    # 第 2 级：华为私有 hwdbDynFdbTable（仍不占 SSH）
    if await _has_rows(credentials, L2MAM_DYN_FDB_PORT):
        return {"mac_source": "snmp_l2mam", "model": model, "firmware": firmware}
    # 第 3 级：CLI（占一次 SSH）
    if _cli_has_rows(credentials):
        return {"mac_source": "cli", "model": model, "firmware": firmware}
    # 三条都不通。型号照样有效——「这台是什么型号」和「MAC 走哪条路」是两件事，
    # 不能因为 FDB 一条都读不到就把型号也一起丢掉。
    return {"mac_source": MAC_SOURCE_UNKNOWN, "model": model, "firmware": firmware}


def probe(switch_id: int, credentials: dict) -> dict:
    """同步入口。调用方在 Celery worker 里用它（Netmiko 是阻塞库）。

    返回 {"mac_source": ..., "model": ..., "firmware": ...}。
    model / firmware 认不出时是 None，**调用方要保持原值不动，不要拿 None 覆盖**。
    """
    if not credentials or not credentials.get("ip_address"):
        raise CollectionNotReady("没有可用凭证")
    return asyncio.run(_probe_async(credentials))