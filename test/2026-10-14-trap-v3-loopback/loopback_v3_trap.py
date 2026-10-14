#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
§15.10 第 6 条：PySNMP v3 TRAP 接收端能否用「发送方 engineID」这条路线闭环。

要验的事（V7 §21.6.2 / §15.10.2 第 6 条）：

1. net-snmp 官方 wiki 说 v3 **TRAP** 的接收端必须按「发送方的 engineID」建 USM 凭据
   （``createUser -e <engineID>``），因为 TRAP 的权威引擎是发送方。
2. 落到 PySNMP 7.1.30 就是 ``config.add_v3_user(..., securityEngineId=<设备 engineID>)``——
   密钥本地化 ``localize_key(masterKey, securityEngineId)`` 用的是它。

**本脚本就是第 6 条的验证，也是 V7 §21.6.2 写法的核对。**

做法：同一进程起两个 SnmpEngine，一个当「设备」（发送端，engineID 固定），
一个当「NAC」（接收端，监听非特权端口）。**不发任何真机流量，纯本机回环。**

三个用例：
  A 正例：接收端 securityEngineId=<设备 engineID>   → 期望收到且解密成功
  B 对照：接收端不传 securityEngineId（用本地默认） → 期望验签失败、收不到
  C 反例：接收端传了另一个 engineID                  → 期望验签失败、收不到

密钥是本地回环测试占位值，不是任何生产凭据。

运行： backend\\.venv\\Scripts\\python.exe loopback_v3_trap.py
"""

import asyncio
import io
import sys
import traceback

from pysnmp.entity import config, engine
from pysnmp.entity.rfc3413 import ntfrcv
from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.proto.rfc1902 import OctetString, Integer
from pysnmp.hlapi.v3arch.asyncio.transport import UdpTransportTarget
from pysnmp.hlapi.v3arch.asyncio.auth import UsmUserData
from pysnmp.hlapi.v3arch.asyncio.context import ContextData
from pysnmp.hlapi.v3arch.asyncio.ntforg import send_notification
from pysnmp.smi.rfc1902 import NotificationType, ObjectIdentity, ObjectType

# ---- 测试用占位参数（不是生产凭据，也不是任何真机上的值）------------------
USER = "u1"
AUTH_KEY = "looptest-auth-key-0123456789"   # 本地回环测试口令
PRIV_KEY = "looptest-priv-key-0123456789"   # 本地回环测试口令

# 模拟「那台设备」的 engineID。首字节 0x80 = enterprise + 格式位，形如华为真实取值。
# 注意：pyasn1 的 OctetString(hexValue=...) **不接受 0x 前缀**，传了会 ValueError。
DEVICE_EID = OctetString(hexValue="80007db034c0ffee0001")
OTHER_EID = OctetString(hexValue="80007db034c0ffee0002")   # 用例 C 的错误 engineID

RECV_PORT = 16200                            # 非特权端口，避开 162 的权限问题

TRAP_OID = "1.3.6.1.6.3.1.1.5.3"             # linkDown（RFC 2863 snmpTraps.3）
IFINDEX_OID = "1.3.6.1.2.1.2.2.1.1"          # ifIndex.1

AUTH_PROTO = config.USM_AUTH_HMAC96_SHA      # 对应 V7 §7.6.9 的 SHA
PRIV_PROTO = config.USM_PRIV_CFB128_AES      # 对应 V7 §7.6.9 的 AES-128


def build_receiver(security_engine_id, label, got):
    """起一个接收端 SnmpEngine。security_engine_id=None 表示不传该参数（用例 B）。

    注意 securityName **全程不传**：PySNMP 的 add_v3_user 里
    `if securityName is None: securityName = userName`，即 securityName 就是用户名，
    engineID 要走 securityEngineId。传错 securityName 会让 usmUserEntry 的索引对不上。
    """
    snmpEngine = engine.SnmpEngine()
    config.add_transport(
        snmpEngine,
        udp.DOMAIN_NAME,
        udp.UdpTransport().open_server_mode(("127.0.0.1", RECV_PORT)),
    )
    kwargs = {}
    if security_engine_id is not None:
        kwargs["securityEngineId"] = security_engine_id
    config.add_v3_user(
        snmpEngine, USER, AUTH_PROTO, AUTH_KEY, PRIV_PROTO, PRIV_KEY, **kwargs
    )

    def on_trap(cb_engine, state_ref, ctx_engine_id, ctx_name, var_binds, cb_ctx):
        # var_binds 是 (ObjectName, value) 的元组序列，value 已是解码后的 ASN.1 值
        rendered = [f"{name}={value.prettyPrint()}" for name, value in var_binds]
        got.append(rendered)
        print(f"    [{label}] 收到 trap，varbind 数={len(var_binds)}")
        for line in rendered:
            print(f"    [{label}]   {line}")

    ntfrcv.NotificationReceiver(snmpEngine, on_trap)
    return snmpEngine


def build_sender():
    """起一个发送端 SnmpEngine，冒充那台设备：engineID 固定为 DEVICE_EID。"""
    snmpEngine = engine.SnmpEngine(snmpEngineID=DEVICE_EID)
    config.add_transport(
        snmpEngine,
        udp.DOMAIN_NAME,
        udp.UdpTransport().open_server_mode(("127.0.0.1", 0)),
    )
    # 发送端也要建同一条凭据，且 securityEngineId 必须是它自己的 engineID，
    # 否则它本地化出来的密钥与设备实际用的对不上。
    config.add_v3_user(
        snmpEngine, USER, AUTH_PROTO, AUTH_KEY, PRIV_PROTO, PRIV_KEY,
        securityEngineId=DEVICE_EID,
    )
    return snmpEngine


async def send_one_trap(snmpEngine):
    target = await UdpTransportTarget.create(
        ("127.0.0.1", RECV_PORT), timeout=2, retries=0
    )
    # varbind 的值必须是 pyasn1 的 ASN.1 类型（Integer），传 Python int 会报
    # "'int' object has no attribute 'getTagSet'"。
    nt = NotificationType(ObjectIdentity(TRAP_OID))
    nt.add_varbinds(ObjectType(ObjectIdentity(IFINDEX_OID), Integer(7)))
    await send_notification(
        snmpEngine,
        UsmUserData(USER, AUTH_KEY, PRIV_KEY, AUTH_PROTO, PRIV_PROTO),
        target,
        ContextData(),
        "trap",
        nt,
    )


async def run_case(label, security_engine_id, expect):
    shown = security_engine_id.prettyPrint() if security_engine_id else "未传（用本地默认 engineID）"
    print(f"\n--- 用例 {label}（期望：{'收到' if expect else '收不到'}）---")
    print(f"    接收端 securityEngineId = {shown}")
    got = []
    rx = build_receiver(security_engine_id, label, got)
    tx = build_sender()
    send_err = None
    try:
        await send_one_trap(tx)
    except Exception as exc:                      # 发送端异常不影响接收端判定
        send_err = f"{type(exc).__name__}: {exc}"
        print(f"    发送端异常：{send_err}")
    try:
        for _ in range(20):                       # 给接收端留出解密与回调的时间
            await asyncio.sleep(0.1)
            if got:
                break
    finally:
        rx.close_dispatcher()
        tx.close_dispatcher()
    ok = bool(got)
    verdict = "符合预期" if ok == expect else "**不符合预期**"
    print(f"    结果：{'收到' if ok else '未收到'}（{len(got)} 条）→ {verdict}")
    return ok == expect


async def main():
    print("=" * 74)
    print("§15.10 第 6 条 —— v3 TRAP 接收端 securityEngineId 路线本地闭环验证")
    print(f"pysnmp : {sys.modules['pysnmp'].__file__}")
    print(f"设备 engineID（模拟）: {DEVICE_EID.prettyPrint()}")
    print(f"接收端监听          : 127.0.0.1:{RECV_PORT}（非特权端口，避开 162 权限）")
    print(f"USM                 : {USER} / SHA / AES-128（口令与 priv 口令相同）")
    print("=" * 74)

    results = {}
    results["A 传对 engineId"] = await run_case("A", DEVICE_EID, expect=True)
    results["B 不传 securityEngineId"] = await run_case("B", None, expect=False)
    results["C 传错 engineId"] = await run_case("C", OTHER_EID, expect=False)

    print("\n" + "=" * 74)
    print("汇总")
    print("=" * 74)
    for k, v in results.items():
        print(f"  {k}: {'通过' if v else '失败'}")
    allok = all(results.values())
    print(f"\n总判定：{'三个用例全部符合预期' if allok else '存在不符合预期的用例，见上'}")
    return 0 if allok else 1


if __name__ == "__main__":
    # 留档自己写文件，避免经过 PowerShell 管道时发生二次编码转换。
    # 本仓库的约定是仓库内文本一律 LF，输出重定向不产生 CRLF。
    import pathlib
    buf = io.StringIO()
    real_stdout = sys.stdout
    sys.stdout = buf
    code = 2
    try:
        code = asyncio.run(main())
    except Exception:
        traceback.print_exc(file=buf)
    finally:
        sys.stdout = real_stdout
    text = buf.getvalue()
    real_stdout.write(text)
    pathlib.Path(__file__).with_name("run-output.txt").write_text(
        text, encoding="utf-8", newline="\n"
    )
    sys.exit(code)