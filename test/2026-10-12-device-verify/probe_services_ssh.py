"""两件事：
  1. sysServices 连续读多次，看它稳不稳定
     第一轮 probe_all_switches 读到 45844094，第二轮 probe_vendor 读到 45850282，
     同一台设备两次不一样。sysServices 应该是固定位掩码（交换机常见 78）。
  2. 新登记两台的 SSH 连通性与 display version（只读）

口令不打印。
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, "D:/test/NetPulse/backend")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402

# sysObjectID 的企业号在第 7 段（下标 6）：1.3.6.1.4.1.<pen>...
ENTERPRISE_INDEX = 6
ENTERPRISES = {
    "2011": "华为 HUAWEI（含数通智选/坤灵）", "56813": "东莞华荣通信技术", "9": "Cisco",
    "232": "HP/Aruba", "25506": "H3C", "14988": "Hikvision", "43": "3Com",
}


def pen_of(oid: str):
    parts = oid.split(".")
    if len(parts) > ENTERPRISE_INDEX and parts[:5] == ["1", "3", "6", "1", "4"]:
        pen = parts[ENTERPRISE_INDEX]
        return pen, ENTERPRISES.get(pen, f"未知企业号 {pen}")
    return None, "非标准前缀"


def load_rows():
    keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
    eng = make_engine(Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        out = []
        for w in s.query(Switch).filter(Switch.is_active == 1).order_by(Switch.id):
            sp = s.get(CredentialProfile, w.snmp_profile_id) if w.snmp_profile_id else None
            hp = s.get(CredentialProfile, w.ssh_profile_id) if w.ssh_profile_id else None
            out.append({
                "id": w.id, "name": w.name, "ip": w.ip_address,
                "v3user": sp.snmp_v3_user if sp else None,
                "auth": sp.snmp_auth_protocol if sp else None,
                "priv": sp.snmp_priv_protocol if sp else None,
                "auth_key": decrypt(keys, sp.snmp_auth_key_encrypted) if sp and sp.snmp_auth_key_encrypted else None,
                "priv_key": decrypt(keys, sp.snmp_priv_key_encrypted) if sp and sp.snmp_priv_key_encrypted else None,
                "ssh_port": (hp.ssh_port or 22) if hp else None,
                "ssh_user": hp.ssh_username if hp else None,
                "ssh_pw": decrypt(keys, hp.ssh_password_encrypted) if hp and hp.ssh_password_encrypted else None,
            })
    return out


async def sysservices_repeat(sw, times=5):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, get_cmd,
    )
    import pysnmp.hlapi.v3arch.asyncio as hl
    from probe_all_switches import AUTH, PRIV

    creds = UsmUserData(sw["v3user"], authKey=sw["auth_key"] or "", privKey=sw["priv_key"] or "",
                        authProtocol=getattr(hl, AUTH[sw["auth"]]),
                        privProtocol=getattr(hl, PRIV[sw["priv"]]))
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((sw["ip"], 161), timeout=4, retries=1)
    ctx = ContextData()
    vals = []
    for _ in range(times):
        ei, es, _i, vb = await asyncio.wait_for(
            get_cmd(engine, creds, target, ctx,
                    ObjectType(ObjectIdentity("1.3.6.1.2.1.1.3.0"))), timeout=10)
        vals.append("[err]" if (ei or es) else str(vb[0][1]))
    oid_val = None
    ei, es, _i, vb = await asyncio.wait_for(
        get_cmd(engine, creds, target, ctx,
                ObjectType(ObjectIdentity("1.3.6.1.2.1.1.2.0"))), timeout=10)
    if not (ei or es):
        oid_val = str(vb[0][1])
    engine.close_dispatcher()
    return vals, oid_val


async def ssh_check(sw):
    from netmiko import ConnectHandler
    from netmiko.exceptions import NetmikoAuthenticationException, NetmikoTimeoutException

    def go():
        return ConnectHandler(
            device_type="huawei_vrp", host=sw["ip"], port=sw["ssh_port"],
            username=sw["ssh_user"], password=sw["ssh_pw"],
            conn_timeout=15, timeout=30, fast_cli=False,
        )

    try:
        conn = await asyncio.get_running_loop().run_in_executor(None, go)
    except NetmikoAuthenticationException as exc:
        return {"ok": False, "error": f"认证失败: {exc}"}
    except NetmikoTimeoutException as exc:
        return {"ok": False, "error": f"连接超时: {exc}"}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    try:
        out = conn.send_command("display version", read_timeout=40)
        return {"ok": True, "version": out}
    except Exception as exc:
        return {"ok": False, "error": f"命令失败: {type(exc).__name__}: {exc}"}
    finally:
        conn.disconnect()


async def run():
    for sw in load_rows():
        print("=" * 74)
        print(f"[{sw['id']}] {sw['name']}  {sw['ip']}")
        print("=" * 74)
        try:
            vals, oid_val = await sysservices_repeat(sw)
            pen, name = pen_of(oid_val) if oid_val else (None, "?")
            print(f"  sysObjectID {oid_val}")
            print(f"    企业号 {pen}  ->  {name}")
            print(f"  sysServices 连读 5 次: {vals}")
            stable = len(set(vals)) == 1
            print(f"    {'稳定' if stable else '【不稳定——同一个值应当恒定】'}")
            if stable and vals[0].isdigit():
                v = int(vals[0])
                print(f"    十进制 {v} = 二进制 {v:032b}")
                print(f"    低 7 位位掩码 = {v & 0x7f}（交换机常见 78）")
        except Exception as exc:
            print(f"  SNMP 读失败: {type(exc).__name__}: {exc}")

        print("\n  --- SSH（只读 display version）---")
        r = await ssh_check(sw)
        if not r["ok"]:
            print(f"    失败: {r['error']}")
        else:
            for line in r["version"].splitlines()[:8]:
                if line.strip():
                    print("   ", line.strip())
        print()


if __name__ == "__main__":
    asyncio.run(run())