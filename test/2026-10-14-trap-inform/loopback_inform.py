#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
§15.10 第 8 条的本地闭环：INFORM 是否真的「不需要逐台 engineID」。

## 为什么必须做这个

2026-10-14 在 `.27`（V200R022C00SPC500）用 `?` 确认了华为 VRP **支持
`snmp-agent target-host inform`**，据此 §21.6.2 已从 TRAP 改成 INFORM。

改方案的全部理由是一条**引用来的说法**，来自 net-snmp 官方 wiki：

    「SNMPv3 INFORM：权威引擎是**接收方**，createUser **不需要 -e**」

而对比 TRAP 的说法是「权威引擎是**发送方**，must be tied to the EngineID sending
the trap」。两条若都成立，INFORM 就能省掉「77 台各注册一条 usmUser」这个最大负担。

**但引用不是实测。** 而且仓库里已经吃过五次「照抄别处写法而不核」的亏
（OID 四次、PySNMP 参数名一次）。所以本条把它验掉。

## 三个用例

> **⚠ 用例 G 的预期在首跑时写错了，实测给出了更准确的结论，见 NOTES.md。**
> 这里写的是**实测后的预期**，不是最初的猜测。

  F 接收端不传 securityEngineId，发送端发 **inform**  → 期望收到
  G 接收端传**错误的** securityEngineId，发送端发 inform → 期望**收不到**
  H 接收端传**错误的** securityEngineId，发送端发 **trap** → 期望收不到（对照）

**F 与 G 合起来才是完整结论**：INFORM 并不是「engineID 随便传都无所谓」，
而是**「固定用接收端自己那一个」**——不传就是用本地默认（即接收端自己的），
所以一条 usmUser 能收全网；**但传错仍然失败**，因为本地化密钥是按那个值算出来的。
H 的作用是确认实验本身没坏（TRAP 传错必须收不到）。

## 顺带验的第二件事

INFORM 属 `rfc3411.CONFIRMED_CLASS_PDUS`，**要求接收端应答**。
本脚本观察发送端是否能拿到响应——若 PySNMP 的 `NotificationReceiver`
自动应答了，NetPulse 侧就不必为应答写任何代码（§21.6.2 的说法）。

密钥是本地回环测试占位值，不是任何生产凭据。

运行： backend\\.venv\\Scripts\\python.exe loopback_inform.py
"""

import asyncio
import io
import pathlib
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

USER = "u1"
AUTH_KEY = "looptest-auth-key-0123456789"
PRIV_KEY = "looptest-priv-key-0123456789"

# 模拟那台设备的 engineID
DEVICE_EID = OctetString(hexValue="80007db034c0ffee0001")
WRONG_EID = OctetString(hexValue="80007db034c0ffee0002")

TRAP_OID = "1.3.6.1.6.3.1.1.5.3"      # linkDown
IFINDEX_OID = "1.3.6.1.2.1.2.2.1.1"   # ifIndex.1

AUTH_PROTO = config.USM_AUTH_HMAC96_SHA
PRIV_PROTO = config.USM_PRIV_CFB128_AES


def build_receiver(security_engine_id, label, got, port):
    """接收端。security_engine_id=None 表示不传该参数。"""
    snmpEngine = engine.SnmpEngine()
    config.add_transport(
        snmpEngine, udp.DOMAIN_NAME,
        udp.UdpTransport().open_server_mode(("127.0.0.1", port)),
    )
    kwargs = {}
    if security_engine_id is not None:
        kwargs["securityEngineId"] = security_engine_id
    # 两种都不传 securityName：它就是用户名，默认等于 userName
    config.add_v3_user(
        snmpEngine, USER, AUTH_PROTO, AUTH_KEY, PRIV_PROTO, PRIV_KEY, **kwargs
    )

    def on_trap(cb_engine, state_ref, ctx_eid, ctx_name, var_binds, cb_ctx):
        rendered = [f"{n}={v.prettyPrint()}" for n, v in var_binds]
        got.append(rendered)
        print(f"    [{label}] 收到 {state_ref} 的通知，varbind 数={len(var_binds)}")

    ntfrcv.NotificationReceiver(snmpEngine, on_trap)
    return snmpEngine


def build_sender():
    snmpEngine = engine.SnmpEngine(snmpEngineID=DEVICE_EID)
    config.add_transport(
        snmpEngine, udp.DOMAIN_NAME,
        udp.UdpTransport().open_server_mode(("127.0.0.1", 0)),
    )
    config.add_v3_user(
        snmpEngine, USER, AUTH_PROTO, AUTH_KEY, PRIV_PROTO, PRIV_KEY,
        securityEngineId=DEVICE_EID,
    )
    return snmpEngine


async def send_one(snmpEngine, port, notify_type):
    """返回 (是否拿到应答, 异常文本)。INFORM 需要接收端应答，这里能观察到。"""
    target = await UdpTransportTarget.create(("127.0.0.1", port), timeout=3, retries=0)
    nt = NotificationType(ObjectIdentity(TRAP_OID))
    nt.add_varbinds(ObjectType(ObjectIdentity(IFINDEX_OID), Integer(7)))
    try:
        await send_notification(
            snmpEngine,
            UsmUserData(USER, AUTH_KEY, PRIV_KEY, AUTH_PROTO, PRIV_PROTO),
            target, ContextData(), notify_type, nt,
        )
        return True, None
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


async def run_case(label, recv_eid, notify_type, port, expect, note):
    print(f"\n--- 用例 {label}（期望：{'收到' if expect else '收不到'}）{note} ---")
    print(f"    notifyType={notify_type}  接收端 securityEngineId="
          f"{recv_eid.prettyPrint() if recv_eid else '未传（用本地默认）'}")
    got = []
    rx = build_receiver(recv_eid, label, got, port)
    tx = build_sender()
    answered, err = False, None
    try:
        answered, err = await send_one(tx, port, notify_type)
        print(f"    发送端：{'拿到应答' if answered else '未拿到应答'}"
              + (f"（{err}）" if err else ""))
        for _ in range(25):
            await asyncio.sleep(0.1)
            if got:
                break
    finally:
        rx.close_dispatcher()
        tx.close_dispatcher()
    ok = bool(got)
    print(f"    结果：{'收到' if ok else '未收到'}（{len(got)} 条）→ "
          f"{'符合预期' if ok == expect else '**不符合预期**'}")
    return ok == expect, answered


async def main():
    print("=" * 76)
    print("§15.10 第 8 条 —— INFORM 是否真的不需要逐台 engineID（本地闭环）")
    print(f"pysnmp : {sys.modules['pysnmp'].__file__}")
    print(f"USM    : {USER} / SHA / AES-128")
    print(f"设备 engineID（模拟）: {DEVICE_EID.prettyPrint()}")
    print("=" * 76)

    results = {}
    answered_inform = False

    ok_f, answered_inform = await run_case(
        "F", None, "inform", 16221, True,
        "（ INFORM 的核心假设：接收端不需要知道发送方 engineID ）")
    results["F inform + 接收端不传 securityEngineId"] = ok_f

    ok_g, _ = await run_case(
        "G", WRONG_EID, "inform", 16222, False,
        "（传错也必须收不到 —— INFORM 是「固定用接收端自己那个」，不是「随便传」）")
    results["G inform + 接收端传错误 engineID"] = ok_g

    ok_h, _ = await run_case(
        "H", WRONG_EID, "trap", 16223, False,
        "（对照：TRAP 传错仍必须收不到，否则说明实验本身有问题 ）")
    results["H trap + 接收端传错误 engineID（对照）"] = ok_h

    print("\n" + "=" * 76)
    print("汇总")
    print("=" * 76)
    for k, v in results.items():
        print(f"  {k}: {'通过' if v else '失败'}")
    allok = all(results.values())
    print(f"\nINFORM 场景下发送端是否拿到应答：{'是' if answered_inform else '否'}")
    print("（INFORM 属 CONFIRMED_CLASS_PDUS，需要接收端应答。"
          "拿到应答即说明 PySNMP 的 NotificationReceiver 已自动应答，"
          "NetPulse 侧不必另写应答代码。）")
    print(f"\n总判定：{'全部符合预期' if allok else '存在不符合预期的用例，见上'}")
    return 0 if allok else 1


if __name__ == "__main__":
    buf = io.StringIO()
    real = sys.stdout
    sys.stdout = buf
    code = 2
    try:
        code = asyncio.run(main())
    except Exception:
        traceback.print_exc(file=buf)
    finally:
        sys.stdout = real
    text = buf.getvalue()
    real.write(text)
    pathlib.Path(__file__).with_name("run-output.txt").write_text(
        text, encoding="utf-8", newline="\n"
    )
    sys.exit(code)