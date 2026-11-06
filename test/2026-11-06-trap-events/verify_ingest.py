"""端到端验证：真 UDP → listener 回调 → 缓冲 → 落库（sqlite）。

**它证明什么、不证明什么**（别读大）：

证明：`handle_varbinds()` → `EventBuffer` → `flush_events()` → 表里真多一行，
      且「白名单内的事件落行、白名单外的不落行但仍计数」这两条同时成立。
不证明：达梦上的 `executemany` 行为。这里用 sqlite，**方言差异不在本脚本的范围**；
      达梦上的落库要等 021 迁移在开发库执行后跑一次真进程（见 NOTES.md）。

不连设备、不读生产库、不占 162 端口（用随机非特权端口）。

用法：
    cd backend && PYTHONPATH=. ./.venv/bin/python ../test/2026-11-06-trap-events/verify_ingest.py
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile

from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config
from pysnmp.entity.engine import SnmpEngine
from pysnmp.hlapi.v3arch.asyncio.auth import UsmUserData
from pysnmp.hlapi.v3arch.asyncio.context import ContextData
from pysnmp.hlapi.v3arch.asyncio.ntforg import send_notification
from pysnmp.hlapi.v3arch.asyncio.transport import UdpTransportTarget
from pysnmp.proto import rfc1902
from pysnmp.smi.rfc1902 import NotificationType, ObjectIdentity, ObjectType
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from netpulse import trap_events
from netpulse.models import TrapEvent
from netpulse.trap_listener import TrapListener, build_engine

USER = "u1"
AUTH_KEY = "looptest-auth-key-0123456789"
PRIV_KEY = "looptest-priv-key-0123456789"
AUTH = config.USM_AUTH_HMAC96_SHA
PRIV = config.USM_PRIV_CFB128_AES
AUTH_DATA = UsmUserData(USER, AUTH_KEY, PRIV_KEY, authProtocol=AUTH, privProtocol=PRIV)

LINK_DOWN = "1.3.6.1.6.3.1.1.5.3"
#: 发端的 engineID。**TRAP 由发送方作权威引擎**，所以接收端必须按它注册一条；
#: 用 INFORM 会多一次 engineID discovery（多收一个包），入口计数就对不上 2 了。
DEVICE_ENGINE_ID_HEX = "8000DDED033CC786D87450"
#: 非白名单（真机 9 条里那 3 条 VTY 日志之一）。**它不该落行，但必须计数。**
HW_USER_LOGIN = "1.3.6.1.4.1.2011.5.25.207.2.2"
IFINDEX = 8


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def _varbinds(ifindex: int):
    """真机 linkDown 的 varbind 形态：`…2.2.1.1.8 = 8`（后缀 == 值）。"""
    return [
        ObjectType(ObjectIdentity("1.3.6.1.2.1.2.2.1.1." + str(ifindex)),
                   rfc1902.Integer32(ifindex)),
        ObjectType(ObjectIdentity("1.3.6.1.2.1.2.2.1.2." + str(ifindex)),
                   rfc1902.OctetString("GigabitEthernet0/0/2")),
        ObjectType(ObjectIdentity("1.3.6.1.2.1.2.2.1.7." + str(ifindex)),
                   rfc1902.Integer32(1)),
        ObjectType(ObjectIdentity("1.3.6.1.2.1.2.2.1.8." + str(ifindex)),
                   rfc1902.Integer32(2)),
    ]


async def main() -> int:
    fd, db_path = tempfile.mkstemp(prefix="netpulse-trap-events-", suffix=".sqlite3")
    os.close(fd)
    engine = create_engine("sqlite:///" + db_path)
    TrapEvent.__table__.create(engine)
    factory = sessionmaker(bind=engine)

    port = _free_port()
    snmp_engine = build_engine()
    # INFORM 由**接收方**作权威引擎，所以本地那条就够；真机 TRAP 还需要按设备 engineID
    # 再接一条（`trap_usm.plan_registrations()` 干的就是这件事），本脚本不涉及。
    config.add_v3_user(snmp_engine, USER, AUTH, AUTH_KEY, PRIV, PRIV_KEY)
    # 第二条：按发端 engineID 注册。TRAP 形态少这一条就一条也收不到
    #（2026-11-06 真机重放实测：单注册 0 条 + usmStatsUnknownUserNames 逐个递增）。
    config.add_v3_user(
        snmp_engine, USER, AUTH, AUTH_KEY, PRIV, PRIV_KEY,
        securityEngineId=rfc1902.OctetString(hexValue=DEVICE_ENGINE_ID_HEX))

    listener = TrapListener(
        snmp_engine,
        client=None,
        session_factory=lambda: factory(),
    )
    listener.start(port, host="127.0.0.1")
    listener.port = port

    target = await UdpTransportTarget.create(("127.0.0.1", port), timeout=3, retries=0)
    # 发端另起一个引擎：与接收端同一个会共用 engineID，INFORM 的权威判定会绕回自己。
    tx = SnmpEngine(snmpEngineID=rfc1902.OctetString(hexValue=DEVICE_ENGINE_ID_HEX))
    config.add_transport(
        tx, udp.DOMAIN_NAME,
        udp.UdpTransport().open_server_mode(("0.0.0.0", 0)))
    config.add_v3_user(tx, USER, AUTH, AUTH_KEY, PRIV, PRIV_KEY,
                       securityEngineId=rfc1902.OctetString(hexValue=DEVICE_ENGINE_ID_HEX))

    for name, oid, varbinds in (
        ("link_down", LINK_DOWN, _varbinds(IFINDEX)),
        ("hwUserLogin", HW_USER_LOGIN, []),
    ):
        notification = NotificationType(ObjectIdentity(oid))
        if varbinds:
            notification.add_varbinds(*varbinds)
        error, status, _index, _ = await send_notification(
            tx, AUTH_DATA, target, ContextData(), "trap", notification)
        print(f"发送 {name}: error={error} status={status}")
    tx.close_dispatcher()

    # 回调在事件循环里跑；给它们一点时间，再冲刷一次缓冲（生产中由每秒任务做）。
    await asyncio.sleep(0.6)
    written = await listener.flush_events()
    snapshot = listener.counters.snapshot()

    with factory() as session:
        rows = session.query(TrapEvent).order_by(TrapEvent.id).all()
        rows_out = [{
            "received_at": trap_events._naive_utc(row.received_at).isoformat() + "Z",
            "source_ip": row.source_ip,
            "event_type": row.event_type,
            "port_ifindex": row.port_ifindex,
            "port_name": row.port_name,
            "admin_status": row.admin_status,
            "oper_status": row.oper_status,
            "outcome": row.outcome,
            "reason": row.reason,
            "security_name": row.security_name,
        } for row in rows]

    report = {
        "port": port,
        "written": written,
        "counters": {
            "packets_seen": snapshot["packets_seen"],
            "decoded_ok": snapshot["decoded_ok"],
            "rejected": snapshot["rejected"],
            "counts": snapshot["counts"],
            "reconcile": snapshot["reconcile"],
        },
        "buffer": listener.events.stats(),
        "rows": rows_out,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))

    problems = []
    if snapshot["packets_seen"] != 2:
        problems.append(f"packets_seen={snapshot['packets_seen']}，期望 2")
    if snapshot["decoded_ok"] != 2:
        problems.append(f"decoded_ok={snapshot['decoded_ok']}，期望 2")
    if not snapshot["reconcile"]["ok"]:
        problems.append("对账不平：" + "；".join(snapshot["reconcile"]["gaps"]))
    if len(rows_out) != 1:
        problems.append(f"落库 {len(rows_out)} 行，期望 1（非白名单不落行）")
    elif rows_out[0]["event_type"] != "link_down" or rows_out[0]["port_ifindex"] != IFINDEX:
        problems.append(f"落库内容不对：{rows_out[0]}")
    if snapshot["counts"].get("ignored_type") != 1:
        problems.append("ignored_type 计数不是 1（非链路事件必须计数、只是不落行）")

    engine.dispose()
    os.unlink(db_path)

    if problems:
        print("\nFAIL：")
        for item in problems:
            print("  - " + item)
        return 1
    print("\nOK：两个包、一条落库、一条只计数，对账平。")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
