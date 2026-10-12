"""判定「SNMP 侧 FDB 需不需要开」。

已经确认的事实：
  - Q-BRIDGE 的 dot1qTpFdbPort / dot1dTpFdbPort 在 agent 树里不存在
    （GETNEXT 从这两处直接跳过，同子树的 dot1dBasePortTable 与 dot1qVlanTable 正常）
  - 整棵 1.3.6.1.4.1.2011（HUAWEI-MIB，含官方查 MAC 表用的
    hwDynMacAddrQueryTable）枚举 0 个节点

本脚本解决一个矛盾：
  设备的视图是 snmp-agent mib-view included HWview internet，掩码 F0。
  按 RFC 3415 的掩码语义，F0 的四个置位对应 internet 之下的第 1..4 号子标识符，
  即 directory(1) / mgmt(2) / experimental(3) / private(4)——
  private 意味着 1.3.6.1.4.1 是放行的，那 2011 子树为什么是空的？

办法：从 1.3.6.1.4 出发做一次 GETNEXT，看 agent 的树在 mib-2 之后
到底还给了什么。这样能区分「视图挡住」和「agent 没实现」。

再顺手做一件事：从 1.3.6.1.2.1.17.5 和 1.3.6.1.2.1.17.2 各做一次 GETNEXT，
把 agent 实际给的相邻节点打出来，确认跳过是真的。

纯只读。
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, "D:/test/NetPulse/backend")

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402


def load_device():
    keys = load_keys(Path("D:/test/NetPulse/backend/.runtime/master.key").read_text(encoding="ascii").strip())
    pw = Path("D:/test/NetPulse/dm8/netpulse.pwd").read_text(encoding="utf-8").strip()
    eng = make_engine(pw)
    with eng.connect() as conn:
        row = conn.execute(text(
            "SELECT p.snmp_v3_user, p.snmp_auth_key_encrypted, p.snmp_priv_key_encrypted, s.ip_address "
            "FROM switches s JOIN credential_profiles p ON p.id = s.snmp_profile_id "
            "WHERE s.is_active = 1 ORDER BY s.id LIMIT 1")).fetchone()
    return {"ip": row[3], "user": row[0],
            "auth_key": decrypt(keys, row[1]) if row[1] else None,
            "priv_key": decrypt(keys, row[2]) if row[2] else None}


async def main(device):
    from pysnmp.hlapi.v3arch.asyncio import (
        ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, UsmUserData, next_cmd, usmAesCfb128Protocol,
        usmHMACSHAAuthProtocol,
    )

    creds = UsmUserData(device["user"],
                        authKey=device["auth_key"] or "", privKey=device["priv_key"] or "",
                        authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol)
    engine = SnmpEngine()
    target = await UdpTransportTarget.create((device["ip"], 161), timeout=3, retries=0)
    ctx = ContextData()

    async def nxt(oid):
        errIndication, errStatus, _i, varBinds = await asyncio.wait_for(
            next_cmd(engine, creds, target, ctx, ObjectType(ObjectIdentity(oid))), timeout=8)
        if errIndication or errStatus:
            return f"[{errIndication or errStatus}]"
        return str(varBinds[0][0])

    print("=== 从 1.3.6.1.4 出发：agent 在 mib-2 之后还给了什么 ===")
    cursor = "1.3.6.1.4"
    for _ in range(30):
        nxt_oid = await nxt(cursor)
        print(f"  {cursor}\n    -> {nxt_oid}")
        if not nxt_oid.startswith("1.3.6.1.4"):
            print("  （已跳出 1.3.6.1.4 子树）")
            break
        cursor = nxt_oid

    print("\n=== 视图边界核对 ===")
    for probe in ("1.3.6.1.1", "1.3.6.1.2", "1.3.6.1.3", "1.3.6.1.4",
                  "1.3.6.1.10", "1.3.6.1.4.1", "1.3.6.1.4.1.2011"):
        print(f"  GETNEXT({probe:<22}) -> {await nxt(probe)}")

    print("\n=== FDB 两张表的相邻节点 ===")
    for probe in ("1.3.6.1.2.1.17.5", "1.3.6.1.2.1.17.2.5",
                  "1.3.6.1.2.1.17.1.4", "1.3.6.1.2.1.17.7.1.4"):
        print(f"  GETNEXT({probe:<22}) -> {await nxt(probe)}")

    engine.close_dispatcher()


if __name__ == "__main__":
    asyncio.run(main(load_device()))