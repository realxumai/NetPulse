"""钉住「v3 trap 接收路径」的两条真事实——**替代原计划的「timeline 预热」判据**。

## 这个文件是在纠一个已写进规格的错结论

2026-11-06 12:20 曾把「台架收到 0 条」定因为 **USM per-engine timeline 从未建立**
（`Peer SNMP engine info missing`），并据此在 V7 §21.6.2 写了「预热 + <300 秒保活」。
**13:5x 用真机原包复核，该定因被推翻**：

把 `/tmp/capture-C.pcap` 里 `.27` 的 **9 个真机 trap 原字节**重放给一个
**全新启动、未做任何预热**的 listener（双注册 + 库里真机凭据）：

| 条件 | 结果 |
|---|---|
| 双注册、**不预热** | **9/9 收下**，六个 `usmStats*` 全 0，varbind 与离线解密逐字一致 |
| **只**注册本地 engineID | **0 条**，`usmStatsUnknownUserNames` **逐个递增到 9** |

## 读漏的是哪一层

`pysnmp==7.1.30` 的 `processIncomingMsg`：**3.2.6「synchronize time with authed peer」在 3.2.7 之前**，
只要 `securityLevel in (1, 2, 3)`（对任何合法 v3 报文恒真）就**无条件**用报文自带的
`boots/time` 写入 `__timeline`。所以 3.2.7 那个 `raise ProtocolError(...)` 对合法报文**不可达**，
`__expire_timeline_info` 的 300 秒过期也**无害**（下一条报文会重新写入）。

⇒ **不做预热、不做保活**。省掉一个常驻定时任务与 0.32 请求/秒；
**也不许以后再加回来**——本文件的两条断言会把「为了修 0 条去加预热」这种改动挡在门外。

## 它守的是哪两件事

1. **双注册是承重的**：`usmUser` 的密钥本地化依赖 engineID，少注册设备那条＝验签失败。
   而它的失败形状**是可诊断的**（`usmStatsUnknownUserNames` 递增），不是「静默收不到」。
   这条替代了 `test_trap_usm.py` 的静态断言——那边只证明「两条密钥不同」，这边证明「少了就真收不到」。
2. **实例后缀的取法**：`ifIndex = 8` 的 varbind 是 `1.3.6.1.2.1.2.2.1.1.8`，
   **不是 `1.3.6.1.2.1.2.2.1.1.1`**（V7 §4.2 已更正；照 `.1` 实现会让 8 号口永远读成 1）。

## 边界（别把它读大）

用的是 **PySNMP 自己造的发端**（口令是仓库里那对 lab 口令），**不是真机字节**：
真机包需要真机 USM 口令才能解开，**不能进仓库**。所以本文件证明的是
「接收路径与双注册/无预热的判断成立」，**不证明**「台架那次 0 条已定因」——
那件事仍未定因，候选已缩到**进程/端口/窗口**（监听没在跑、NAT 落点、`--seconds` 已退出）。
"""

import asyncio
import socket
import unittest

from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config, engine
from pysnmp.entity.rfc3413 import ntfrcv
from pysnmp.hlapi.v3arch.asyncio.auth import UsmUserData
from pysnmp.hlapi.v3arch.asyncio.context import ContextData
from pysnmp.hlapi.v3arch.asyncio.ntforg import send_notification
from pysnmp.hlapi.v3arch.asyncio.transport import UdpTransportTarget
from pysnmp.proto import rfc1902
from pysnmp.smi.rfc1902 import NotificationType, ObjectIdentity, ObjectType

#: 与 `.27` 实测形态一致：**发端自己的 engineID**（trap 的权威引擎是发送方）。
DEVICE_ENGINE_ID_HEX = "8000DDED033CC786D87450"
USER = "u1"
AUTH_KEY = "looptest-auth-key-0123456789"
PRIV_KEY = "looptest-priv-key-0123456789"
AUTH = config.USM_AUTH_HMAC96_SHA
PRIV = config.USM_PRIV_CFB128_AES

TRAP_OID_0 = "1.3.6.1.6.3.1.1.4.1.0"
LINK_DOWN = "1.3.6.1.6.3.1.1.5.3"
IF_INDEX_COLUMN = "1.3.6.1.2.1.2.2.1.1"
IFINDEX = 8  # 真机那次是 Gi0/0/2、ifIndex=8；故意不取 1，才能测出「取列实例后缀」的错法

USM_STATS = (
    "usmStatsUnsupportedSecLevels",
    "usmStatsNotInTimeWindows",
    "usmStatsUnknownUserNames",
    "usmStatsUnknownEngineIDs",
    "usmStatsWrongDigests",
    "usmStatsDecryptionErrors",
)


def _free_udp_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def _usm_stats(snmp_engine):
    """六个 `usmStats*` 的当前值。**服务端下发原始计数，测试也不做算术。**"""
    mib = snmp_engine.get_mib_builder()
    return {
        name: int(mib.import_symbols("__SNMP-USER-BASED-SM-MIB", name)[0].syntax)
        for name in USM_STATS
    }


class TrapReceivePathTests(unittest.IsolatedAsyncioTestCase):
    """真 UDP 回环，两个引擎、两个方向；不连设备、不读库。"""

    async def _round_trip(self, register_device_engine_id: bool):
        """起 listener → 发一条 authPriv trap → 返回 (收到的 varbind 列表, 计数器)。

        **刻意不做任何 timeline 预热**：这正是要钉住的那件事。
        """
        port = _free_udp_port()
        received = []

        rx = engine.SnmpEngine()
        config.add_transport(
            rx, udp.DOMAIN_NAME,
            udp.UdpTransport().open_server_mode(("127.0.0.1", port)))
        # ① 本地 engineID 一条（INFORM 形态用）
        config.add_v3_user(rx, USER, AUTH, AUTH_KEY, PRIV, PRIV_KEY)
        # ② 设备自己的 engineID 一条（TRAP 形态用）——**少这条就收不到**
        if register_device_engine_id:
            config.add_v3_user(
                rx, USER, AUTH, AUTH_KEY, PRIV, PRIV_KEY,
                securityEngineId=rfc1902.OctetString(hexValue=DEVICE_ENGINE_ID_HEX))

        def on_notification(_eng, _state_ref, _ctx_eid, _ctx_name, var_binds, _ctx):
            received.append([(str(name), value) for name, value in var_binds])

        ntfrcv.NotificationReceiver(rx, on_notification)
        await asyncio.sleep(0.2)  # 让 transport 真正进事件循环

        device_eid = rfc1902.OctetString(hexValue=DEVICE_ENGINE_ID_HEX)
        tx = engine.SnmpEngine(snmpEngineID=device_eid)
        config.add_transport(
            tx, udp.DOMAIN_NAME,
            udp.UdpTransport().open_server_mode(("0.0.0.0", 0)))
        config.add_v3_user(tx, USER, AUTH, AUTH_KEY, PRIV, PRIV_KEY,
                           securityEngineId=device_eid)

        target = await UdpTransportTarget.create(("127.0.0.1", port), timeout=3, retries=0)
        notification = NotificationType(ObjectIdentity(LINK_DOWN))
        # **按真机形态发**：`ifIndex` 的 varbind 是 `…2.2.1.1.<ifIndex> = <ifIndex>`，
        # 列 OID 带自己的实例后缀（真机抓包里就是 `…1.1.8 = 8`）。
        # 写成不带实例的 `…2.2.1.1` 会让「取后缀」这条判据测不到东西。
        notification.add_varbinds(
            ObjectType(ObjectIdentity(f"{IF_INDEX_COLUMN}.{IFINDEX}"),
                       rfc1902.Integer(IFINDEX)),
            ObjectType(ObjectIdentity(f"1.3.6.1.2.1.2.2.1.7.{IFINDEX}"),
                       rfc1902.Integer(1)),   # ifAdminStatus up
            ObjectType(ObjectIdentity(f"1.3.6.1.2.1.2.2.1.8.{IFINDEX}"),
                       rfc1902.Integer(2)),   # ifOperStatus down
        )

        try:
            await send_notification(
                tx, UsmUserData(USER, AUTH_KEY, PRIV_KEY, AUTH, PRIV),
                target, ContextData(), "trap", notification)
            for _ in range(40):  # 最多等 2 秒；正常 50ms 内到
                await asyncio.sleep(0.05)
                if received:
                    break
            stats = _usm_stats(rx)
        finally:
            tx.close_dispatcher()
            rx.close_dispatcher()
        return received, stats

    async def test_accepted_without_any_prewarm(self):
        """**不预热也能收**——推翻「必须预热 timeline」的那条结论。

        如果谁把「启动先预热 / <300 秒保活」加回 `trap_usm.py`，本测试不会红
        （多一次 GET 不影响收包），但本文件的 docstring 与 V7 §21.6.2 会先被问到；
        **这里守的是「没有任何前置状态也能收下第一条」这个事实本身**。
        """
        received, stats = await self._round_trip(register_device_engine_id=True)

        self.assertEqual(len(received), 1, f"未预热竟然收不到；计数器={stats}")
        self.assertEqual(stats, {name: 0 for name in USM_STATS},
                         "收下了就不该有任何 usmStats 拒绝计数")

    async def test_varbind_uses_instance_suffix_not_dot_one(self):
        """`ifIndex=8` ⇒ `…2.2.1.1.8`。**照 `.1` 实现会让 8 号口读成 1。**"""
        received, _ = await self._round_trip(register_device_engine_id=True)
        self.assertEqual(len(received), 1)

        varbinds = dict((oid, value.prettyPrint()) for oid, value in received[0])
        self.assertEqual(varbinds.get(TRAP_OID_0), LINK_DOWN)
        self.assertEqual(varbinds.get(f"{IF_INDEX_COLUMN}.{IFINDEX}"), str(IFINDEX),
                         "ifIndex 必须落在自己那一列实例上（取列名 + 后缀）")
        self.assertNotIn(f"{IF_INDEX_COLUMN}.1", varbinds,
                         "`.1` 只对 1 号口成立；照它取会让所有端口都读成 1")

    async def test_missing_device_registration_is_rejected_and_counted(self):
        """**少注册设备那条 engineID 就真收不到**，且失败是**可诊断的**。

        判据是 `usmStatsUnknownUserNames` **递增**（不是「六项全 0」那种不可观测的形状）——
        这条把「双注册可以顺手简化成一条」这个退化挡在门外，
        并且给出排查现场时的第一眼读数。
        """
        received, stats = await self._round_trip(register_device_engine_id=False)

        self.assertEqual(len(received), 0, "只注册本地 engineID 竟然也收到了——判据失效")
        self.assertEqual(stats["usmStatsUnknownUserNames"], 1,
                         f"凭据找不到必须留下计数；实际={stats}")


if __name__ == "__main__":
    unittest.main()
