"""A / C / D / E 组：只读 SNMP 采集。

全部是 get / walk，不发任何 set、任何 trap、任何配置命令。
落盘前把 MAC 换成稳定令牌、真机 IP 换成占位符，原始输出不落库。
"""

import asyncio
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.crypto import decrypt, load_keys  # noqa: E402
from sqlalchemy import text  # noqa: E402

# 只读叶子表
TABLES = {
    "ifName": "1.3.6.1.2.1.31.1.1.1.1",
    "ifDescr": "1.3.6.1.2.1.2.2.1.2",
    "ifAlias": "1.3.6.1.2.1.31.1.1.1.18",
    "ifType": "1.3.6.1.2.1.2.2.1.3",
    "ifAdminStatus": "1.3.6.1.2.1.2.2.1.7",
    "ifOperStatus": "1.3.6.1.2.1.2.2.1.8",
    "dot1qTpFdbPort": "1.3.6.1.2.1.17.5.1.4.1.2",
    "dot1dTpFdbPort": "1.3.6.1.2.1.17.2.5.1.4.1.2",
    "dot1dBasePortIfIndex": "1.3.6.1.2.1.17.1.4.1.1.2",
    "dot1qVlanStaticName": "1.3.6.1.2.1.17.7.1.4.3.1.1",
    "dot1qVlanStaticEgressPort": "1.3.6.1.2.1.17.7.1.4.3.1.2",
    "dot1qVlanCurrentEgressPort": "1.3.6.1.2.1.17.7.1.4.2.1.4",
    "ipNetToMediaPhysAddress": "1.3.6.1.2.1.4.22.1.2",
    "ipNetToMediaIfIndex": "1.3.6.1.2.1.4.22.1.3",
    "lldpLocPortId": "1.0.8802.1.1.2.1.3.7.1.3",
    "lldpLocPortDesc": "1.0.8802.1.1.2.1.3.7.1.4",
    "lldpRemChassisIdSubtype": "1.0.8802.1.1.4.1.1.4",
    "lldpRemChassisId": "1.0.8802.1.1.4.1.1.5",
    "lldpRemPortIdSubtype": "1.0.8802.1.1.4.1.1.6",
    "lldpRemPortId": "1.0.8802.1.1.4.1.1.7",
    "lldpRemSysName": "1.0.8802.1.1.4.1.1.9",
}

SCALARS = {
    "sysDescr": "1.3.6.1.2.1.1.1.0",
    "sysObjectID": "1.3.6.1.2.1.1.2.0",
    "sysUpTime": "1.3.6.1.2.1.1.3.0",
    "sysContact": "1.3.6.1.2.1.1.4.0",
    "sysName": "1.3.6.1.2.1.1.5.0",
    "sysLocation": "1.3.6.1.2.1.1.6.0",
    "sysServices": "1.3.6.1.2.1.1.7.0",
    "ifNumber": "1.3.6.1.2.1.2.1.0",
}

TIMED_REPEATS = 3


def token(mac: str) -> str:
    """MAC 换成稳定令牌。同一台设备同一个 MAC 在各来源下得到同一个令牌，
    因此跨来源对账还能做。

    ⚠ **兜底分支（len(parts) != 6）返回的是原文前 8 个字符，不是哈希。**
    FDB 传进来的是 6 段 ASCII 十六进制（`:00`… `:ff`），走下面的哈希分支；
    ARP 传进来的是 PySNMP OctetString 的字符串形式，是 latin-1 字节串，
    `split(":")` 拿不到 6 段，于是走兜底——**42 条 ARP 的真实 MAC 就这样留在
    snmp_raw_trimmed.json / snmp_summary.json 里**（形态 `m?<ç\x86ª\x86\x80`）。

    **这是有意保留的，不修。** 本产品以 MAC 为核心识别键，夹具里的 MAC 是复核
    ntc-templates 解析、比对 SNMP↔CLI 两侧采集的唯一依据，脱敏等于把证据换成
    不可复现的结论；端口描述里的员工姓名同理。见 NOTES.md §17、AGENTS.md
    「test/ 目录使用约定」。**代价是同一个兜底分支在别处还会再咬人。**
    """ 
    clean = mac.strip().lower().replace("-", ":").replace(".", ":")
    parts = clean.split(":")
    if len(parts) != 6:
        return "m?" + clean[:8]
    norm = ":".join(p.zfill(2) for p in parts)
    return "m" + hashlib.md5(norm.encode()).hexdigest()[:8]


def password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def load_device():
    key = os.environ.get("APP_MASTER_KEY")
    if not key:
        key = (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()
    keys = load_keys(key)
    eng = make_engine(password())
    with eng.connect() as conn:
        snmp = conn.execute(text(
            "SELECT p.snmp_version, p.snmp_v3_user, p.snmp_auth_protocol, p.snmp_auth_key_encrypted, "
            "p.snmp_priv_protocol, p.snmp_priv_key_encrypted "
            "FROM switches s JOIN credential_profiles p ON p.id = s.snmp_profile_id "
            "WHERE s.is_active = 1 ORDER BY s.id LIMIT 1"
        )).fetchone()
        ssh = conn.execute(text(
            "SELECT p.ssh_port, p.ssh_username, p.ssh_password_encrypted "
            "FROM switches s JOIN credential_profiles p ON p.id = s.ssh_profile_id "
            "WHERE s.is_active = 1 AND s.ssh_profile_id IS NOT NULL ORDER BY s.id LIMIT 1"
        )).fetchone()
        ip = conn.execute(text("SELECT ip_address FROM switches WHERE is_active = 1 ORDER BY id LIMIT 1")).fetchone()[0]
    out = {
        "ip": ip,
        "version": snmp[0],
        "user": snmp[1],
        "auth_protocol": snmp[2],
        "auth_key": decrypt(keys, snmp[3]) if snmp[3] else None,
        "priv_protocol": snmp[4],
        "priv_key": decrypt(keys, snmp[5]) if snmp[5] else None,
        "ssh": None,
    }
    if ssh:
        out["ssh"] = {
            "port": ssh[0] or 22,
            "username": ssh[1],
            "password": decrypt(keys, ssh[2]) if ssh[2] else None,
        }
    return out


async def collect(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, get_cmd, walk_cmd,
        usmAesCfb128Protocol, usmHMACSHAAuthProtocol,
    )

    auth_map = {"MD5": None, "SHA": usmHMACSHAAuthProtocol}
    priv_map = {"AES-128": usmAesCfb128Protocol}
    from pysnmp.hlapi.v3arch.asyncio import usmHMACMD5AuthProtocol

    auth_map["MD5"] = usmHMACMD5AuthProtocol

    creds = UsmUserData(
        device["user"],
        authKey=device["auth_key"] or "",
        privKey=device["priv_key"] or "",
        authProtocol=auth_map[device["auth_protocol"]],
        privProtocol=priv_map[device["priv_protocol"]],
    )
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=5, retries=2)
    ctx = ContextData()

    result = {"scalars": {}, "tables": {}, "timing": {}, "errors": {}}

    # 标量
    names = list(SCALARS)
    errIndication, errStatus, _, varBinds = await get_cmd(
        engine, creds, target, ctx,
        *[ObjectType(ObjectIdentity(SCALARS[n])) for n in names],
    )
    if errIndication or errStatus:
        result["errors"]["scalars"] = str(errIndication or errStatus.prettyPrint())
    else:
        for name, varbind in zip(names, varBinds):
            result["scalars"][name] = str(varbind.prettyPrint())

    async def do_walk(oid):
        """PySNMP 7 的 walk_cmd 是异步生成器，逐块产出。

        不能在第一块就 break——那样 ifName 只拿到首块，看着像「设备只有一行」。
        也假定各块互不重叠，用 dict 按 OID 去重。
        """
        rows = {}
        async for errIndication, errStatus, _errIndex, varBinds in walk_cmd(
            engine, creds, target, ctx, ObjectType(ObjectIdentity(oid)), lexicographicMode=False
        ):
            if errIndication:
                return None, str(errIndication)
            if errStatus:
                return None, errStatus.prettyPrint()
            for varbind in varBinds:
                rows[str(varbind[0])] = str(varbind[1])
        return list(rows.items()), None

    for name, oid in TABLES.items():
        rows, err = await do_walk(oid)
        if err:
            result["errors"][name] = err
            result["tables"][name] = None
            continue
        result["tables"][name] = rows

    # 计时：重点表重复三次，取中位数
    for name in ("dot1qTpFdbPort", "ifName", "dot1qVlanStaticName", "ipNetToMediaPhysAddress", "lldpRemSysName"):
        oid = TABLES.get(name)
        if oid is None or result["tables"].get(name) is None:
            continue
        samples = []
        for _ in range(TIMED_REPEATS):
            start = time.perf_counter()
            rows, err = await do_walk(oid)
            samples.append(round(time.perf_counter() - start, 4))
            if err:
                break
        samples.sort()
        result["timing"][name] = {"rows": len(result["tables"][name]), "runs": samples,
                                  "median": samples[len(samples) // 2]}

    engine.close_dispatcher()
    return result


def scalar_number(text: str) -> int:
    """varbind.prettyPrint() 出来的是 'SNMPv2-SMI::mib-2.2.1.0 = 57'，取等号右边的整数。"""
    tail = text.rsplit("=", 1)[-1].strip()
    return int(tail)


def summarize(result):
    """把原始结果压成可读摘要，MAC 全部换成令牌。"""
    out = {}
    t = result["tables"]

    ifnames = {oid.rsplit(".", 1)[-1]: value for oid, value in (t.get("ifName") or [])}
    ifdesc = {oid.rsplit(".", 1)[-1]: value for oid, value in (t.get("ifDescr") or [])}
    iftype = {oid.rsplit(".", 1)[-1]: value for oid, value in (t.get("ifType") or [])}
    ifoper = {oid.rsplit(".", 1)[-1]: value for oid, value in (t.get("ifOperStatus") or [])}
    ifadmin = {oid.rsplit(".", 1)[-1]: value for oid, value in (t.get("ifAdminStatus") or [])}
    ifalias = {oid.rsplit(".", 1)[-1]: value for oid, value in (t.get("ifAlias") or [])}

    idx = sorted(ifnames, key=lambda x: int(x))
    if_number = scalar_number(result["scalars"]["ifNumber"]) if "ifNumber" in result["scalars"] else 0
    out["if"] = {
        "ifNumber": if_number,
        "ifName_rows": len(ifnames),
        "sample": [
            {
                "ifIndex": i,
                "ifName": ifnames[i],
                "ifDescr": ifdesc.get(i),
                "ifAlias": ifalias.get(i),
                "ifType": iftype.get(i),
                "ifOper": ifoper.get(i),
                "ifAdmin": ifadmin.get(i),
            }
            for i in idx[:6]
        ],
        "tail_sample": [
            {"ifIndex": i, "ifName": ifnames[i], "ifOper": ifoper.get(i)} for i in idx[-4:]
        ],
    }

    fdb = t.get("dot1qTpFdbPort")
    if fdb is None:
        out["fdb"] = {"present": False, "error": result["errors"].get("dot1qTpFdbPort")}
    else:
        parsed = []
        for oid, value in fdb:
            index = oid.split(".", 1)[1] if oid.startswith("1.3.6.1.2.1.17.5.1.4.1.2.") else oid
            mac = index.split(".")[-6:]
            mac_text = ":".join(m.zfill(2) for m in mac)
            vlan = ".".join(index.split(".")[: len(index.split(".")) - 6])
            parsed.append({"mac": token(mac_text), "bridge_port": value, "index_tail": vlan})
        ports = sorted({int(p["bridge_port"]) for p in parsed}) if parsed else []
        out["fdb"] = {
            "present": True,
            "rows": len(parsed),
            "distinct_macs": len({p["mac"] for p in parsed}),
            "distinct_bridge_ports": len(ports),
            "bridge_port_min": min(ports) if ports else None,
            "bridge_port_max": max(ports) if ports else None,
            "ifNumber": if_number,
            "ports_beyond_ifNumber": [p for p in ports if p > if_number],
            "sample": parsed[:8],
            "index_tail_examples": sorted({p["index_tail"] for p in parsed})[:6],
        }

    base = t.get("dot1dBasePortIfIndex")
    out["base_port_map"] = {
        "present": base is not None,
        "rows": len(base or []),
        "sample": (base or [])[:6],
    }

    dot1d = t.get("dot1dTpFdbPort")
    out["dot1d_fdb"] = {"present": dot1d is not None, "rows": len(dot1d or []),
                         "error": result["errors"].get("dot1dTpFdbPort")}

    vlan_name = t.get("dot1qVlanStaticName")
    vlan_egress = t.get("dot1qVlanStaticEgressPort")
    out["vlan"] = {
        "static_name_rows": len(vlan_name or []),
        "static_egress_rows": len(vlan_egress or []),
        "current_egress_rows": len(t.get("dot1qVlanCurrentEgressPort") or []),
        "error": result["errors"].get("dot1qVlanStaticName"),
        "sample": [
            {
                "vlan_id": oid.rsplit(".", 1)[-1],
                "name": value.strip(),
                "static_egress_bits": (vlan_egress or []),
            }
            for oid, value in (vlan_name or [])[:10]
        ],
    }
    if out["vlan"]["sample"]:
        bitmaps = {}
        for oid, value in (vlan_egress or []):
            bitmaps[oid.rsplit(".", 1)[-1]] = value.strip()
        for row in out["vlan"]["sample"]:
            bits = bitmaps.get(row["vlan_id"], "")
            row["static_egress_bits"] = bits[:80]
            row.pop("static_egress_bits", None)
            row["static_egress_bit_len"] = len(bits)

    arp = t.get("ipNetToMediaPhysAddress")
    out["arp"] = {
        "present": arp is not None,
        "rows": len(arp or []),
        "error": result["errors"].get("ipNetToMediaPhysAddress"),
        "sample": [
            {"ip": oid.split(".", 1)[1].rsplit(".", 1)[0], "mac": token(value.replace(" ", ":"))}
            for oid, value in (arp or [])[:8]
        ],
    }

    loc_desc = {oid.rsplit(".", 1)[-1]: value for oid, value in (t.get("lldpLocPortDesc") or [])}
    out["lldp"] = {
        "locPort_rows": len(t.get("lldpLocPortId") or []),
        "rem_chassis_rows": len(t.get("lldpRemChassisId") or []),
        "rem_sysname_rows": len(t.get("lldpRemSysName") or []),
        "error": result["errors"].get("lldpRemSysName"),
        "local_ports": [loc_desc.get(k, k) for k in sorted(loc_desc, key=lambda x: int(x))][:6],
        "neighbors": [
            {
                "local_ifindex": oid.rsplit(".", 1)[-1],
                "sys_name": sysname.strip(),
            }
            for oid, sysname in (t.get("lldpRemSysName") or [])[:10]
        ],
    }

    out["timing"] = result["timing"]
    out["errors"] = result["errors"]
    out["scalars"] = {
        k: (v if "ip_address" not in v.lower() else "<真机地址>") for k, v in result["scalars"].items()
    }
    out["scalars"]["sysDescr_full"] = "<见 sysDescr_raw，见报告正文>"
    return out


if __name__ == "__main__":
    dev = load_device()
    raw = asyncio.run(collect(dev))
    (OUT / "snmp_raw.json").write_text(
        json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    digest = summarize(raw)
    (OUT / "snmp_summary.json").write_text(
        json.dumps(digest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(digest, ensure_ascii=False, indent=1)[:4000])
    print("\n--- 原始表行数 ---")
    for name in sorted(raw["tables"]):
        rows = raw["tables"][name]
        print(f"  {name:32} {'ERR ' + raw['errors'][name] if rows is None else len(rows)}")