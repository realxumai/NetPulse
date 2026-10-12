"""对库里所有在册交换机做一次只读取数。

每台按自己的档案取凭证与算法（v2c/v3，auth/priv），逐台独立会话，不共用连接。
一台失败不影响其它台。

采的项：
  sysDescr / sysObjectID / sysServices / ifNumber   —— 身份与版本
  dot1qTpFdbPort / dot1dTpFdbPort                  —— MAC 主路径，最关键
  dot1dBasePortIfIndex / dot1qVlanStaticName        —— 同子树的对照组
  ipNetToMediaPhysAddress / lldpRemSysName          —— 通道三与拓扑
每项记录行数与耗时；walk 结果只统计行数，不落盘 MAC 明文。

口令不打印。纯只读。
"""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, "D:/test/NetPulse/backend")

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402

AUTH = {"MD5": "usmHMACMD5AuthProtocol", "SHA": "usmHMACSHAAuthProtocol"}
PRIV = {
    "DES": "usmDESPrivProtocol", "3DES": "usm3DESEDEPrivProtocol",
    "AES-128": "usmAesCfb128Protocol", "AES-192": "usmAesCfb192Protocol",
    "AES-256": "usmAesCfb256Protocol",
}

SCALARS = {
    "sysDescr": "1.3.6.1.2.1.1.1.0",
    "sysObjectID": "1.3.6.1.2.1.1.2.0",
    "sysServices": "1.3.6.1.2.1.1.3.0",
    "ifNumber": "1.3.6.1.2.1.2.1.0",
}

TABLES = {
    "dot1qTpFdbPort": "1.3.6.1.2.1.17.5.1.4.1.2",
    "dot1dTpFdbPort": "1.3.6.1.2.1.17.2.5.1.4.1.2",
    "dot1dBasePortIfIndex": "1.3.6.1.2.1.17.1.4.1.1",
    "dot1qVlanStaticName": "1.3.6.1.2.1.17.7.1.4.3.1.1",
    "ipNetToMediaPhysAddress": "1.3.6.1.2.1.4.22.1.2",
    "lldpRemSysName": "1.0.8802.1.1.2.1.3.1.5",
}


def load_rows():
    keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
    eng = make_engine(Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        rows = []
        for w in s.query(Switch).filter(Switch.is_active == 1).order_by(Switch.id):
            sp = s.get(CredentialProfile, w.snmp_profile_id) if w.snmp_profile_id else None
            hp = s.get(CredentialProfile, w.ssh_profile_id) if w.ssh_profile_id else None
            rows.append({
                "id": w.id, "name": w.name, "ip": w.ip_address,
                "snmp": None if sp is None else {
                    "name": sp.name, "version": sp.snmp_version, "user": sp.snmp_v3_user,
                    "auth": sp.snmp_auth_protocol, "priv": sp.snmp_priv_protocol,
                    "community": decrypt(keys, sp.snmp_community_encrypted) if sp.snmp_community_encrypted else None,
                    "auth_key": decrypt(keys, sp.snmp_auth_key_encrypted) if sp.snmp_auth_key_encrypted else None,
                    "priv_key": decrypt(keys, sp.snmp_priv_key_encrypted) if sp.snmp_priv_key_encrypted else None,
                },
                "ssh": None if hp is None else {
                    "name": hp.name, "port": hp.ssh_port or 22, "user": hp.ssh_username,
                    "password": decrypt(keys, hp.ssh_password_encrypted) if hp.ssh_password_encrypted else None,
                },
            })
    return rows


async def probe_one(sw):
    from pysnmp.hlapi.v3arch.asyncio import (
        CommunityData, ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, get_cmd, next_cmd,
        usmAesCfb128Protocol, usmHMACMD5AuthProtocol, usmHMACSHAAuthProtocol,
    )
    import pysnmp.hlapi.v3arch.asyncio as hl

    cred = sw["snmp"]
    if cred is None:
        return {"error": "没有绑定 SNMP 档案"}

    if cred["version"] == "v3":
        auth_proto = getattr(hl, AUTH[cred["auth"]])
        priv_proto = getattr(hl, PRIV[cred["priv"]])
        creds = UsmUserData(
            cred["user"], authKey=cred["auth_key"] or "", privKey=cred["priv_key"] or "",
            authProtocol=auth_proto, privProtocol=priv_proto)
        label = f"v3 {cred['user']} {cred['auth']}+{cred['priv']}"
    else:
        creds = CommunityData(cred["community"], mpModel=1)
        label = f"{cred['version']} community"

    engine = SnmpEngine()
    out = {"label": label, "scalars": {}, "tables": {}}
    try:
        target = await UdpTransportTarget.create((sw["ip"], 161), timeout=4, retries=1)
        ctx = ContextData()

        for name, oid in SCALARS.items():
            t0 = time.perf_counter()
            try:
                ei, es, _i, vb = await asyncio.wait_for(
                    get_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=10)
                dt = time.perf_counter() - t0
                if ei:
                    out["scalars"][name] = f"[{ei}]"
                elif es:
                    out["scalars"][name] = f"[{es.prettyPrint()[:40]}]"
                else:
                    value = str(vb[0][1])
                    out["scalars"][name] = value if len(value) <= 90 else value[:90] + "..."
                    out["scalars"][name + "_sec"] = round(dt, 2)
            except asyncio.TimeoutError:
                out["scalars"][name] = "[超时]"

        for name, base in TABLES.items():
            cursor, count = base, 0
            t0 = time.perf_counter()
            budget = 200 if "Vlan" in name else 3000
            try:
                for _ in range(budget):
                    ei, es, _i, vb = await asyncio.wait_for(
                        next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(cursor))), timeout=8)
                    if ei or es:
                        break
                    oid = str(vb[0][0])
                    if not oid.startswith(base + "."):
                        break
                    count += 1
                    cursor = oid
                    if count >= budget:
                        count = -1  # 截断
                        break
            except asyncio.TimeoutError:
                pass
            dt = time.perf_counter() - t0
            shown = f"{count}{'+' if count < 0 else ''}"
            out["tables"][name] = (shown, round(dt, 2))
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        engine.close_dispatcher()
    return out


async def run():
    rows = load_rows()
    print(f"在册交换机 {len(rows)} 台\n")
    results = {}
    for sw in rows:
        print("=" * 74)
        print(f"[{sw['id']}] {sw['name']}  {sw['ip']}")
        print("=" * 74)
        result = await probe_one(sw)
        results[sw["id"]] = result
        if "error" in result:
            print(f"  失败: {result['error']}\n")
            continue
        print(f"  档案: {result['label']}")
        print("  --- 身份 ---")
        for k in ("sysDescr", "sysObjectID", "sysServices", "ifNumber"):
            if k in result["scalars"]:
                sec = result["scalars"].get(k + "_sec")
                print(f"    {k:<14} {result['scalars'][k]}" + (f"   ({sec}s)" if sec else ""))
        print("  --- 表 ---")
        for k, (rows_txt, sec) in result["tables"].items():
            flag = "  <== 有数据" if rows_txt not in ("0", "0+") else ""
            print(f"    {k:<26} {rows_txt:>6} 行   {sec:>6}s{flag}")
        print()

    import json
    Path("D:/test/NetPulse/test/2026-10-12-device-verify").mkdir(parents=True, exist_ok=True)
    Path("D:/test/NetPulse/test/2026-10-12-device-verify/multi_switch_probe.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("已写入 multi_switch_probe.json")


if __name__ == "__main__":
    asyncio.run(run())