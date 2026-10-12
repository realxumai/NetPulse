"""MAC 采集路径的探测实现。见 V7 §4.3.1。

三级判据，按顺序试，先标准后私有、最后才占 SSH：

  1. Q-BRIDGE 的 dot1qTpFdbPort                -> 'snmp'
  2. 华为私有 hwdbDynFdbTable（HUAWEI-L2MAM-MIB）-> 'snmp_l2mam'
  3. Netmiko 的 display mac-address              -> 'cli'
  4. 都不通                                      -> 'unknown'

前两级都要求**有行**。0 行不算通过——现场 V200R010 的 Q-BRIDGE 恒 0 行，
但 FDB 实际有 416 条，走第 2 级就能拿到。

与采集的区别：探测只回答「走哪条路」，不结算、不碰 miss_rounds、不刷
last_collect_time，返回的 MAC 明文一律不落库、不回传。

索引布局见 vendor/mibs/README.md。凭证只在本模块内解密使用。
"""

from __future__ import annotations

import asyncio
import re

from netpulse.checks import (
    L2MAM_DYN_FDB_PORT,
    L2MAM_INDEX_SEGMENTS,
    MAC_SOURCE_UNKNOWN,
)
from netpulse.snmp_source import CollectionNotReady

# 标准表：只判有没有行，不关心每行内容
QBRIDGE_FDB = "1.3.6.1.2.1.17.5.1.4.1.2"

# 探测每张表的行数上限。超过这个数只说明「有数据」，不必走完。
ROW_BUDGET = 8

_MAC_HYPHEN = re.compile(r"^\s*([0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4})\s+(\d+)\S*\s+(\S+)")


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

    布局是 [MAC 6 字节][VLAN][VSI 名长度][VSI 名各字节]，实测恒 9 段。
    **MAC 不带长度前缀**——agent 直接把 6 个字节写成 6 个子标识符。
    """
    parts = index_tail.split(".")
    if len(parts) != L2MAM_INDEX_SEGMENTS:
        return None
    if not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts[:7]):
        return None
    mac = ":".join(f"{int(p):02x}" for p in parts[:6])
    vlan = int(parts[6])
    try:
        length = int(parts[7])
        vsi = "".join(chr(int(c)) for c in parts[8:8 + length]) if length else ""
    except (ValueError, IndexError):
        vsi = ""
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


async def _probe_async(credentials: dict) -> str:
    # 第 1 级：标准 Q-BRIDGE
    if await _has_rows(credentials, QBRIDGE_FDB):
        return "snmp"
    # 第 2 级：华为私有 hwdbDynFdbTable（仍不占 SSH）
    if await _has_rows(credentials, L2MAM_DYN_FDB_PORT):
        return "snmp_l2mam"
    # 第 3 级：CLI（占一次 SSH）
    if _cli_has_rows(credentials):
        return "cli"
    return MAC_SOURCE_UNKNOWN


def probe(switch_id: int, credentials: dict) -> str:
    """同步入口。调用方在 Celery worker 里用它（Netmiko 是阻塞库）。"""
    if not credentials or not credentials.get("ip_address"):
        raise CollectionNotReady("没有可用凭证")
    return asyncio.run(_probe_async(credentials))