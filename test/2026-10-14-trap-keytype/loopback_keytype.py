#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
§15.10 第 9 条：档案里的 SNMPv3 密钥是「口令」还是「十六进制串」，对 trap 场景是否有影响。

要验的那句断言（V7 §7.6.9.7）：

    「密钥可以是口令，也可以是十六进制串，两种都由 PySNMP 处理，档案不区分。
      界面输入框不校验字符集，避免把合法的十六进制串拒掉。」

**这句话在轮询场景下成立过，但它是针对查询写的，从没在 trap 接收端验过。**
trap 接收端与查询侧的区别在于：接收端要**先本地化再存表**（见 §21.6.2 与第 6 条），
所以多一个"传进来的字符串到底被当成什么"的问题。

四个用例（全部纯本机回环，不发任何真机流量）：

  A 两端都 PASSPHRASE + 口令串            → 期望收到（当前做法，基准）
  B 两端都 PASSPHRASE + 十六进制串        → 期望收到（验「档案不区分」那句）
  C 发送端 PASSPHRASE / 接收端 LOCALIZED  → 期望收到（验两种 keyType 等价）
  D 发送端 PASSPHRASE / 接收端 不传 keyType → 期望收到（确认默认值就是 PASSPHRASE）

密钥是本地回环测试占位值，不是任何生产凭据。

运行： backend\\.venv\\Scripts\\python.exe loopback_keytype.py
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
DEVICE_EID = OctetString(hexValue="80007db034c0ffee0001")

AUTH_PROTO = config.USM_AUTH_HMAC96_SHA
PRIV_PROTO = config.USM_PRIV_CFB128_AES

# 两种「档案里可能存进去的字符串」
AUTH_PASSPHRASE = "looptest-auth-key-0123456789"          # 典型口令
AUTH_HEXSTRING = "a1b2c3d4e5f60718293a4b5c6d7e8f9011223344"  # 40 字符十六进制串
PRIV_PASSPHRASE = "looptest-priv-key-0123456789"
PRIV_HEXSTRING = "11223344556677889900aabbccddeeff0011223344"

TRAP_OID = "1.3.6.1.6.3.1.1.5.3"
IFINDEX_OID = "1.3.6.1.2.1.2.2.1.1"


def localize(auth_pass, priv_pass, engine_id):
    """把 passphrase 走一遍 USM 的两步派生，得到「已本地化」的 authKey / privKey。

    与 config.add_v3_user 内部用的是同一套函数（RFC 3414 A.2）：
        masterKey = hash_passphrase(pass)
        localKey  = localize_key(masterKey, engineID)

    复现这一步是为了验 keyType 的等价性——如果 PASSPHRASE 算出来的和
    LOCALIZED 喂进去的不一样，用例 C 就会失败。
    """
    master_auth = config.AUTH_SERVICES[AUTH_PROTO].hash_passphrase(auth_pass)
    local_auth = config.AUTH_SERVICES[AUTH_PROTO].localize_key(master_auth, engine_id)
    master_priv = config.PRIV_SERVICES[PRIV_PROTO].hash_passphrase(AUTH_PROTO, priv_pass)
    local_priv = config.PRIV_SERVICES[PRIV_PROTO].localize_key(AUTH_PROTO, master_priv, engine_id)
    return local_auth, local_priv


def build_receiver(auth_key, priv_key, key_type, label, got, port):
    snmpEngine = engine.SnmpEngine()
    config.add_transport(
        snmpEngine, udp.DOMAIN_NAME,
        udp.UdpTransport().open_server_mode(("127.0.0.1", port)),
    )
    kwargs = {}
    if key_type is not None:
        kwargs["authKeyType"] = key_type
        kwargs["privKeyType"] = key_type
    config.add_v3_user(
        snmpEngine, USER, AUTH_PROTO, auth_key, PRIV_PROTO, priv_key,
        securityEngineId=DEVICE_EID, **kwargs
    )

    def on_trap(cb_engine, state_ref, ctx_eid, ctx_name, var_binds, cb_ctx):
        got.append([f"{n}={v.prettyPrint()}" for n, v in var_binds])

    ntfrcv.NotificationReceiver(snmpEngine, on_trap)
    return snmpEngine


def build_sender(auth_key, priv_key):
    snmpEngine = engine.SnmpEngine(snmpEngineID=DEVICE_EID)
    config.add_transport(
        snmpEngine, udp.DOMAIN_NAME,
        udp.UdpTransport().open_server_mode(("127.0.0.1", 0)),
    )
    # 发送端固定用 PASSPHRASE，作为「设备侧」的基准形态
    config.add_v3_user(
        snmpEngine, USER, AUTH_PROTO, auth_key, PRIV_PROTO, priv_key,
        securityEngineId=DEVICE_EID,
        authKeyType=config.USM_KEY_TYPE_PASSPHRASE,
        privKeyType=config.USM_KEY_TYPE_PASSPHRASE,
    )
    return snmpEngine


async def send_one(snmpEngine, port, auth_key, priv_key):
    target = await UdpTransportTarget.create(("127.0.0.1", port), timeout=2, retries=0)
    nt = NotificationType(ObjectIdentity(TRAP_OID))
    nt.add_varbinds(ObjectType(ObjectIdentity(IFINDEX_OID), Integer(7)))
    await send_notification(
        snmpEngine,
        UsmUserData(USER, auth_key, priv_key, AUTH_PROTO, PRIV_PROTO),
        target, ContextData(), "trap", nt,
    )


async def run_case(label, recv_auth, recv_priv, key_type, port, expect, note,
                   send_auth=AUTH_PASSPHRASE, send_priv=PRIV_PASSPHRASE):
    print(f"\n--- 用例 {label}（期望：{'收到' if expect else '收不到'}）{note} ---")
    got = []
    rx = build_receiver(recv_auth, recv_priv, key_type, label, got, port)
    tx = build_sender(send_auth, send_priv)
    try:
        await send_one(tx, port, send_auth, send_priv)
        for _ in range(20):
            await asyncio.sleep(0.1)
            if got:
                break
    except Exception as exc:
        print(f"    发送端异常：{type(exc).__name__}: {exc}")
    finally:
        rx.close_dispatcher()
        tx.close_dispatcher()
    ok = bool(got)
    print(f"    结果：{'收到' if ok else '未收到'}（{len(got)} 条）→ "
          f"{'符合预期' if ok == expect else '**不符合预期**'}")
    return ok == expect


async def main():
    print("=" * 74)
    print("§15.10 第 9 条 —— 密钥是口令还是十六进制串 / keyType 三种模式是否等价")
    print(f"pysnmp : {sys.modules['pysnmp'].__file__}")
    print(f"USM    : {USER} / SHA / AES-128")
    print(f"engineID: {DEVICE_EID.prettyPrint()}")
    print("=" * 74)

    local_auth, local_priv = localize(AUTH_PASSPHRASE, PRIV_PASSPHRASE, DEVICE_EID)
    print(f"\nPASSPHRASE 派生出本地化 authKey = {local_auth.prettyPrint()[:24]}… ({len(local_auth)} 字节)")
    print(f"PASSPHRASE 派生出本地化 privKey = {local_priv.prettyPrint()[:24]}… ({len(local_priv)} 字节)")
    print(f"USM_KEY_TYPE_PASSPHRASE={config.USM_KEY_TYPE_PASSPHRASE} "
          f"MASTER={config.USM_KEY_TYPE_MASTER} LOCALIZED={config.USM_KEY_TYPE_LOCALIZED}")

    results = {}
    results["A 两端口令串 + PASSPHRASE"] = await run_case(
        "A", AUTH_PASSPHRASE, PRIV_PASSPHRASE, config.USM_KEY_TYPE_PASSPHRASE,
        16211, True, "（基准：当前做法）")

    results["B 两端十六进制串 + PASSPHRASE"] = await run_case(
        "B", AUTH_HEXSTRING, PRIV_HEXSTRING, config.USM_KEY_TYPE_PASSPHRASE,
        16212, True, "（验「档案不区分口令与十六进制串」——两端填同一个串）",
        send_auth=AUTH_HEXSTRING, send_priv=PRIV_HEXSTRING)

    results["C 接收端 LOCALIZED"] = await run_case(
        "C", local_auth, local_priv, config.USM_KEY_TYPE_LOCALIZED,
        16213, True, "（验 PASSPHRASE 与 LOCALIZED 等价）")

    results["D 接收端不传 keyType"] = await run_case(
        "D", AUTH_PASSPHRASE, PRIV_PASSPHRASE, None,
        16214, True, "（确认默认值就是 PASSPHRASE）")

    results["E 两端密钥串不同（安全对照）"] = await run_case(
        "E", AUTH_HEXSTRING, PRIV_HEXSTRING, config.USM_KEY_TYPE_PASSPHRASE,
        16215, False, "（接收端填 hex、发送端填口令 —— 必须收不到）")

    print("\n" + "=" * 74)
    print("汇总")
    print("=" * 74)
    for k, v in results.items():
        print(f"  {k}: {'通过' if v else '失败'}")
    allok = all(results.values())
    print(f"\n总判定：{'五个用例全部符合预期' if allok else '存在不符合预期的用例，见上'}")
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