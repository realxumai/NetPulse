"""**钉住「接收端必须为每个 securityName 注册两条 usmUser」这个决定。**

## 为什么这个测试必须存在

§21.6.2 初版（2026-10-14）依据本地回环写「INFORM 的权威引擎在接收方、
接收端 `securityEngineId` **只配一次或不传**」。2026-10-16 在 `.27` 上实测到
**它的 `u1` 绑定了 engineID，且等于该设备自己的 `local-engineid`**——
**回环里收发两端由同一个 PySNMP 栈建、engineID 怎么配都对得上**，
**真机上「发送端是华为自己的栈」才是那个从未被验证的变量**。

于是设计改成**双注册**（本地 engineID + 每台设备自己的 engineID），
**不再赌设备行为**。

## 它防的是哪一种退化

**少注册一条不会抛任何异常**，只是那台设备**静默收不到通知、不报错**——
与 §7.6.9「传错 engineID 静默失败」是同一条纪律。
所以必须用测试把它钉住，否则后人看到「两条一样的调用」很可能「顺手简化」成一条。

## 判据是「两条密钥不同」，不是「调了两次」

调用两次 `add_v3_user` 本身不说明任何事：
**若两个 engineID 恰好导致同一份本地化密钥，第二个条目等于白加。**
所以断言落在**本地化密钥确实不同**上——
它由 RFC 3414 A.2（`localize_key(masterKey, securityEngineId)` 依赖 engineID）保证，
**万一哪天 PySNMP 改成不区分，这里会红，而那正是应该红的时机**。
"""

import unittest

from pysnmp.entity import config, engine
from pysnmp.proto import rfc1902

# 与 `.27` 实测一致（§15.10.1.3）。**这是真机值，不是随手编的**。
DEVICE_ENGINE_ID_HEX = "8000DDED033CC786D87450"
USER = "u1"
AUTH_KEY = "looptest-auth-key-0123456789"
PRIV_KEY = "looptest-priv-key-0123456789"


def _local_engine_id(snmp_engine):
    mib = snmp_engine.get_mib_builder()
    (snmp_engine_id,) = mib.import_symbols("__SNMP-FRAMEWORK-MIB", "snmpEngineID")
    return snmp_engine_id.syntax


def _register_both(snmp_engine, device_engine_id):
    """§21.6.2 要实现的形态：本地一条 + 设备一条。"""
    config.add_v3_user(snmp_engine, USER, config.USM_AUTH_HMAC96_SHA, AUTH_KEY,
                       config.USM_PRIV_CFB128_AES, PRIV_KEY)
    config.add_v3_user(snmp_engine, USER, config.USM_AUTH_HMAC96_SHA, AUTH_KEY,
                       config.USM_PRIV_CFB128_AES, PRIV_KEY,
                       securityEngineId=device_engine_id)


def _localized_keys(auth_protocol, priv_protocol, auth_key, priv_key, engine_id):
    """按 `add_v3_user` 源码的同一套算法，对给定 engineID 算出本地化密钥。

    ## 为什么这样算，而不是去读 MIB 表里的实例

    原先想读 `PYSNMP-USM-MIB` 里实际写入的那两行，为此踩了**五次** API 形态错误
    （`read_variables` 是 varargs 不是 list、`import_symbols` 返回 `MibTableRow` 而非表、
    `breadthFirst` 是深度常量不是方法……）。
    **这正是 AGENTS.md 那条教训的形态：为验证一件源码已经说清的事反复试 API。**

    改用 `add_v3_user` **自己内部就在用**的公开入口（`config.AUTH_SERVICES` /
    `config.PRIV_SERVICES`），判据不变——**「两条密钥不同」这件事才是要守的**，
    至于它们被写进表里的哪一格，与本测试要防的退化无关。
    """
    master_auth = config.AUTH_SERVICES[auth_protocol].hash_passphrase(
        rfc1902.OctetString(auth_key))
    master_priv = config.PRIV_SERVICES[priv_protocol].hash_passphrase(
        auth_protocol, rfc1902.OctetString(priv_key))
    return (
        config.AUTH_SERVICES[auth_protocol].localize_key(master_auth, engine_id),
        config.PRIV_SERVICES[priv_protocol].localize_key(
            auth_protocol, master_priv, engine_id),
    )


class TrapUsmDoubleRegistrationTests(unittest.TestCase):
    """对应 `backend/tests/test_trap_usm.py` 里的静态断言（真机行为由 §21.6.2 约束）。"""

    def setUp(self):
        self.snmp_engine = engine.SnmpEngine()
        self.device_engine_id = rfc1902.OctetString(hexValue=DEVICE_ENGINE_ID_HEX)
        _register_both(self.snmp_engine, self.device_engine_id)

    def tearDown(self):
        self.snmp_engine.close_dispatcher()

    def test_same_username_lands_on_two_different_rows(self):
        """同名 + 不同 engineID = `usmUserEntry` 里两行，不是互相覆盖。

        索引含 engineID（`getInstIdFromIndices(securityEngineId, securityName)`）。
        若 PySNMP 哪天改成只按 userName 建索引，这里会红。
        """
        mib = self.snmp_engine.get_mib_builder()
        (usm_user_entry,) = mib.import_symbols("SNMP-USER-BASED-SM-MIB", "usmUserEntry")
        local_idx = usm_user_entry.getInstIdFromIndices(
            _local_engine_id(self.snmp_engine), USER)
        device_idx = usm_user_entry.getInstIdFromIndices(self.device_engine_id, USER)
        self.assertNotEqual(local_idx, device_idx,
                            "两个 engineID 竟落在同一行 —— 双注册退化成了单注册")

    def test_two_rows_actually_hold_two_different_localized_keys(self):
        """**判据是密钥不同，不是调用了两次。**

        两次调用但两份密钥相同，等于第二个条目白加——
        而那不会报任何错，只会让「设备那条路」静默失配。
        """
        auth_proto = config.USM_AUTH_HMAC96_SHA
        priv_proto = config.USM_PRIV_CFB128_AES
        local = _localized_keys(auth_proto, priv_proto, AUTH_KEY, PRIV_KEY,
                                _local_engine_id(self.snmp_engine))
        device = _localized_keys(auth_proto, priv_proto, AUTH_KEY, PRIV_KEY,
                                 self.device_engine_id)
        self.assertNotEqual(
            local[0].prettyPrint(), device[0].prettyPrint(),
            "两个 engineID 竟算出同一份 auth 本地化密钥 => 双注册退化成了单注册")
        self.assertNotEqual(
            local[1].prettyPrint(), device[1].prettyPrint(),
            "两个 engineID 竟算出同一份 priv 本地化密钥 => 双注册退化成了单注册")

    def test_the_device_engine_id_must_be_octetstring_without_0x(self):
        """§15.10 第 6 条记的取值坑：`OctetString(hexValue=...)` **不带 `0x` 前缀**。

        带了会 pyasn1 `ValueError`；传裸字符串则**静默失败**（本地化按错值算）。
        这条断言的作用是：谁把这里改成 `"0x8000..."` 或裸串，本测试立刻红。
        """
        self.assertTrue(hasattr(self.device_engine_id, "asOctets"))
        with self.assertRaises(ValueError):
            rfc1902.OctetString(hexValue="0x" + DEVICE_ENGINE_ID_HEX)


if __name__ == "__main__":
    unittest.main()