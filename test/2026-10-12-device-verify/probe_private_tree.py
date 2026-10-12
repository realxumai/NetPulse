import asyncio, sys
from pathlib import Path
sys.path.insert(0, "D:/test/NetPulse/backend")
from netpulse.crypto import decrypt, load_keys
from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa
from sqlalchemy import text

keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
pw = Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip()
eng = make_engine(pw)
with eng.connect() as c:
    r = c.execute(text(
        "SELECT p.snmp_v3_user, p.snmp_auth_key_encrypted, p.snmp_priv_key_encrypted, s.ip_address "
        "FROM switches s JOIN credential_profiles p ON p.id = s.snmp_profile_id "
        "WHERE s.is_active = 1 ORDER BY s.id LIMIT 1")).fetchone()
ip, user, ak, pk = r[3], r[0], decrypt(keys, r[1]), decrypt(keys, r[2])

async def go():
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget,
        UsmUserData, next_cmd, usmAesCfb128Protocol, usmHMACSHAAuthProtocol)
    creds = UsmUserData(user, authKey=ak, privKey=pk,
                        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol)
    e = SnmpEngine()
    t = await UdpTransportTarget.create((ip, 161), timeout=3, retries=0)
    ctx = ContextData()
    # 枚举华为企业子树顶层，看看 agent 暴露了哪些私有 MIB
    cursor = "1.3.6.1.4.1.2011"
    seen = []
    for _ in range(400):
        ei, es, _i, vb = await asyncio.wait_for(
            next_cmd(e, creds, t, ctx, ObjectType(ObjectIdentity(cursor))), timeout=8)
        if ei or es: break
        oid = str(vb[0][0])
        if not oid.startswith("1.3.6.1.4.1.2011."): break
        rest = oid[len("1.3.6.1.4.1.2011."):]
        depth = rest.count(".") + 1
        if depth <= 2:
            seen.append((oid, depth))
        cursor = oid
    print(f"1.3.6.1.4.1.2011 下（深度<=2）共 {len(seen)} 个节点：")
    for oid, d in seen:
        print("  " + "  " * (d - 1) + oid)
    e.close_dispatcher()

asyncio.run(go())
