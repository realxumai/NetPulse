"""钉住 `trap_usm.plan_registrations()` 的六条判据。

## 为什么测「计划」而不是测「注册有没有抛异常」

`add_v3_user` 少调一次**不会抛任何异常**，只是那台设备静默 0 条。
所以判据必须在**调用之前**：哪些进了计划、哪些因为什么没进、本地那条有没有重复。
`test_trap_receive_path.py` 证明「双注册的两条都真能收」，
本文件证明「该注册的都进了计划、不该注册的都有具体原因」——两件事，缺一不可。

## 每个 skip 原因都有一个用例

合并原因等于把「没配 engineID」与「协议填错」混成一件事，
而这两种在现场的处置完全不同（前者要 SSH 读，后者要改档案）。
"""

import unittest

from cryptography.fernet import Fernet
from pysnmp.entity import config, engine
from pysnmp.proto import rfc1902

from netpulse import trap_usm

# 与 `test_trap_usm.py` 同一对 lab 口令，便于对照。
AUTH_KEY = "looptest-auth-key-0123456789"
PRIV_KEY = "looptest-priv-key-0123456789"
DEVICE_ENGINE_ID_HEX = "8000DDED033CC786D87450"


def _row(**overrides):
    row = {
        "switch_id": 3172,
        "snmp_version": "v3",
        "snmp_v3_user": "u1",
        "snmp_auth_protocol": "SHA",
        "auth_key": AUTH_KEY,
        "snmp_priv_protocol": "AES-128",
        "priv_key": PRIV_KEY,
        "snmp_engine_id": DEVICE_ENGINE_ID_HEX,
    }
    row.update(overrides)
    return row


class PlanRegistrationTests(unittest.TestCase):
    def test_one_switch_yields_local_plus_device(self):
        """一台设备 ⇒ **两条**：本地一条、设备一条。"""
        registrations, skips = trap_usm.plan_registrations([_row()])

        self.assertEqual(skips, [])
        self.assertEqual([r.scope for r in registrations],
                         [trap_usm.SCOPE_LOCAL, trap_usm.SCOPE_DEVICE])
        self.assertIsNone(registrations[0].engine_id_hex)
        self.assertEqual(registrations[1].engine_id_hex, DEVICE_ENGINE_ID_HEX)
        self.assertEqual(registrations[1].switch_id, 3172)

    def test_n_switches_share_exactly_one_local_registration(self):
        """77 台共用一份档案 ⇒ 本地那条**只注册一次**，设备那条 77 条。

        这条防的是「把本地那条也放进逐台循环」：77 台就会调 77 次
        `add_v3_user`，每次覆盖同一行，**不报错但白做 76 次**，
        而且日志里「已注册 154 条」会让人以为准备得很充分。
        """
        rows = [_row(switch_id=1000 + i, snmp_engine_id=f"8000DDED{i:014X}")
                for i in range(77)]
        registrations, skips = trap_usm.plan_registrations(rows)

        self.assertEqual(skips, [])
        local = [r for r in registrations if r.scope == trap_usm.SCOPE_LOCAL]
        device = [r for r in registrations if r.scope == trap_usm.SCOPE_DEVICE]
        self.assertEqual(len(local), 1)
        self.assertEqual(len(device), 77)

    def test_missing_engine_id_is_skipped_but_local_still_registered(self):
        """**缺 `snmp_engine_id` 不是「整台跳过」，而是「只少 TRAP 那一条」。**

        INFORM 形态还能收，所以本地那条必须照注册；把整台丢掉会让
        「本来 INFORM 能通」变成「什么都收不到」。
        """
        registrations, skips = trap_usm.plan_registrations(
            [_row(snmp_engine_id=None)])

        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0].reason, trap_usm.SKIP_MISSING_ENGINE_ID)
        self.assertEqual([r.scope for r in registrations], [trap_usm.SCOPE_LOCAL])

    def test_bad_engine_id_is_distinguished_from_missing(self):
        """坏值（奇数长度/非十六进制）与空值**分开计**——处置方式不同。"""
        for bad in ("8000DDED0", "8000ZZ", "0x"):
            registrations, skips = trap_usm.plan_registrations(
                [_row(snmp_engine_id=bad)])
            self.assertEqual(skips[0].reason, trap_usm.SKIP_BAD_ENGINE_ID, bad)
            self.assertEqual(len(registrations), 1, "本地那条仍要注册")

    def test_two_switches_with_same_engine_id_are_flagged(self):
        """两台报同一个 engineID + 同一组口令 ⇒ 第二条会**覆盖**第一条（不报错）。

        这是设备克隆/重建的典型症状。不计数的话，现场只会看到
        「A 能收、B 收不到」，而两条注册调用的返回值一模一样。
        """
        registrations, skips = trap_usm.plan_registrations([
            _row(switch_id=1),
            _row(switch_id=2),
        ])

        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0].reason, trap_usm.SKIP_DUPLICATE_ENGINE_ID)
        self.assertEqual(skips[0].switch_id, 2)
        device = [r for r in registrations if r.scope == trap_usm.SCOPE_DEVICE]
        self.assertEqual(len(device), 1)

    def test_same_engine_id_with_different_keys_is_allowed(self):
        """同 engineID 但口令不同 ⇒ **两条都留**（不同口令不能合并）。"""
        registrations, skips = trap_usm.plan_registrations([
            _row(switch_id=1),
            _row(switch_id=2, auth_key="another-auth-key-xxxx", priv_key="another-priv-key-xxxx"),
        ])

        self.assertEqual(skips, [])
        device = [r for r in registrations if r.scope == trap_usm.SCOPE_DEVICE]
        self.assertEqual(len(device), 2)

    def test_v2c_switch_is_skipped_not_silently_registered(self):
        """v2c 走 community、**没有可注册的 `usmUser`**，不能假装注册了。"""
        registrations, skips = trap_usm.plan_registrations(
            [_row(snmp_version="v2c")])

        self.assertEqual(registrations, [])
        self.assertEqual(skips[0].reason, trap_usm.SKIP_NOT_V3)

    def test_protocols_outside_the_v7_intersection_are_rejected(self):
        """`SHA224` 在 PySNMP 里有、在 §7.6.9 交集里没有 ⇒ 跳过并计数。

        这条防的是「照抄 PySNMP 的枚举」：`config` 里 SHA224/256/384/512
        都在，但华为不支持，注册成功也只会换来电台上的一串静默失败。
        """
        _, skips = trap_usm.plan_registrations(
            [_row(snmp_auth_protocol="SHA224")])
        self.assertEqual(skips[0].reason, trap_usm.SKIP_UNSUPPORTED_AUTH)

        _, skips = trap_usm.plan_registrations(
            [_row(snmp_priv_protocol="AES-512")])
        self.assertEqual(skips[0].reason, trap_usm.SKIP_UNSUPPORTED_PRIV)

    def test_priv_without_key_is_not_silently_downgraded(self):
        """填了 `AES-128` 却没给 priv 口令 ⇒ 跳过，**不降级成 authNoPriv**。

        降级的形状是「注册成功、设备发 authPriv 时 `DecryptionErrors` 递增」，
        比直接跳过难查得多。
        """
        _, skips = trap_usm.plan_registrations([_row(priv_key=None)])
        self.assertEqual(skips[0].reason, trap_usm.SKIP_UNSUPPORTED_PRIV)

    def test_auth_no_priv_is_supported(self):
        """`authNoPriv`（没配 priv）是合法形态，不该被误杀。"""
        registrations, skips = trap_usm.plan_registrations(
            [_row(snmp_priv_protocol=None, priv_key=None)])

        self.assertEqual(skips, [])
        device = [r for r in registrations if r.scope == trap_usm.SCOPE_DEVICE]
        self.assertIsNone(device[0].priv_protocol)


class NormalizeEngineIdTests(unittest.TestCase):
    def test_three_site_notations_normalize_to_the_same_value(self):
        """`display` 输出、抄录、带 `0x` 前缀三种写法必须归一。"""
        for raw in (DEVICE_ENGINE_ID_HEX,
                    "0x" + DEVICE_ENGINE_ID_HEX.lower(),
                    "80:00:dd:ed:03:3c:c7:86:d8:74:50"):
            self.assertEqual(trap_usm.normalize_engine_id(raw),
                             DEVICE_ENGINE_ID_HEX, raw)

    def test_unknown_shapes_return_none_instead_of_guessing(self):
        """解析不出来就 `None`。**猜一个的代价是那台静默收不到**。"""
        for raw in (None, "", "8000D", "ZZZZ", "0x"):
            self.assertIsNone(trap_usm.normalize_engine_id(raw), raw)


class RegisterAllTests(unittest.TestCase):
    """真写进 `usmUser`：两条必须落在**两行**，且密钥不同。"""

    def setUp(self):
        self.snmp_engine = engine.SnmpEngine()

    def tearDown(self):
        self.snmp_engine.close_dispatcher()

    def _local_engine_id(self):
        mib = self.snmp_engine.get_mib_builder()
        (symbol,) = mib.import_symbols("__SNMP-FRAMEWORK-MIB", "snmpEngineID")
        return symbol.syntax

    def test_both_rows_land_and_hold_different_keys(self):
        registrations, _ = trap_usm.plan_registrations([_row()])
        result = trap_usm.register_all(self.snmp_engine, registrations)
        self.assertEqual(result.registered, 2)
        self.assertEqual(result.failed, [])

        mib = self.snmp_engine.get_mib_builder()
        (entry,) = mib.import_symbols("SNMP-USER-BASED-SM-MIB", "usmUserEntry")
        local_idx = entry.getInstIdFromIndices(self._local_engine_id(), "u1")
        device_idx = entry.getInstIdFromIndices(
            rfc1902.OctetString(hexValue=DEVICE_ENGINE_ID_HEX), "u1")
        self.assertNotEqual(local_idx, device_idx,
                            "两条注册落到了同一行 —— 设备那条把本地那条覆盖了")

        # 判据是**密钥不同**，不是「调了两次」：同 engineID 时两次调用
        # 会算出同一份密钥、覆盖同一行，而返回值一模一样。
        auth = config.AUTH_SERVICES[config.USM_AUTH_HMAC96_SHA]
        master_local = auth.hash_passphrase(rfc1902.OctetString(AUTH_KEY))
        key_local = auth.localize_key(master_local, self._local_engine_id())
        key_device = auth.localize_key(
            master_local, rfc1902.OctetString(hexValue=DEVICE_ENGINE_ID_HEX))
        self.assertNotEqual(key_local.prettyPrint(), key_device.prettyPrint())

    def test_bad_hex_does_not_abort_the_rest(self):
        """一条坏行只记 `failed`，**不许中断其余**：中断的代价是全部收不到。"""
        good = trap_usm.Registration(
            trap_usm.SCOPE_LOCAL, "u1", config.USM_AUTH_HMAC96_SHA, AUTH_KEY,
            config.USM_PRIV_CFB128_AES, PRIV_KEY)
        bad = trap_usm.Registration(
            trap_usm.SCOPE_DEVICE, "u1", config.USM_AUTH_HMAC96_SHA, AUTH_KEY,
            config.USM_PRIV_CFB128_AES, PRIV_KEY, engine_id_hex="0xZZ")
        result = trap_usm.register_all(self.snmp_engine, [bad, good])

        self.assertEqual(result.registered, 1)
        self.assertEqual(result.failed_count, 1)


class DescribeTests(unittest.TestCase):
    def test_counts_are_split_by_scope_and_reason(self):
        """观测接口要能分开「本地几条/设备几条」与「因为什么跳过」。"""
        rows = [_row(switch_id=1),
                _row(switch_id=2, snmp_engine_id=None),
                _row(switch_id=3, snmp_engine_id="bad")]
        registrations, skips = trap_usm.plan_registrations(rows)
        summary = trap_usm.describe(registrations, skips)

        self.assertEqual(summary["registered"], {"local": 1, "device": 1})
        self.assertEqual(summary["skipped"],
                         {trap_usm.SKIP_MISSING_ENGINE_ID: 1,
                          trap_usm.SKIP_BAD_ENGINE_ID: 1})
        self.assertEqual(summary["devices_without_engine_id"], 2)


class CredentialMergeTests(unittest.TestCase):
    """覆盖列优先、档案回落；两边口径必须与采集侧一致。"""

    def setUp(self):
        self.keys = [Fernet(Fernet.generate_key())]

    def test_switch_override_columns_win_over_profile(self):
        from netpulse.crypto import encrypt

        switch = {
            "id": 3172, "snmp_version": "v3", "snmp_v3_user": "override-user",
            "snmp_auth_protocol": "MD5",
            "snmp_auth_key_encrypted": encrypt(self.keys, "override-auth"),
            "snmp_priv_protocol": "DES",
            "snmp_priv_key_encrypted": encrypt(self.keys, "override-priv"),
            "snmp_engine_id": DEVICE_ENGINE_ID_HEX,
        }
        profile = {"snmp_version": "v3", "snmp_v3_user": "profile-user",
                   "snmp_auth_protocol": "SHA", "snmp_auth_key": "profile-auth",
                   "snmp_priv_protocol": "AES-128", "snmp_priv_key": "profile-priv"}

        merged = trap_usm.snmp_credential(switch, profile, self.keys)
        self.assertEqual(merged["snmp_v3_user"], "override-user")
        self.assertEqual(merged["auth_key"], "override-auth")
        self.assertEqual(merged["priv_key"], "override-priv")

    def test_profile_is_used_when_override_is_empty(self):
        switch = {"id": 1, "snmp_version": "v3", "snmp_v3_user": None,
                  "snmp_auth_protocol": None, "snmp_auth_key_encrypted": None,
                  "snmp_priv_protocol": None, "snmp_priv_key_encrypted": None,
                  "snmp_engine_id": DEVICE_ENGINE_ID_HEX}
        profile = {"snmp_version": "v3", "snmp_v3_user": "profile-user",
                   "snmp_auth_protocol": "SHA", "snmp_auth_key": "profile-auth",
                   "snmp_priv_protocol": "AES-128", "snmp_priv_key": "profile-priv"}

        merged = trap_usm.snmp_credential(switch, profile, self.keys)
        self.assertEqual(merged["snmp_v3_user"], "profile-user")
        self.assertEqual(merged["auth_key"], "profile-auth")
        # 合并结果能直接进计划，不留半个凭据
        registrations, skips = trap_usm.plan_registrations([merged])
        self.assertEqual(skips, [])
        self.assertEqual(len(registrations), 2)


if __name__ == "__main__":
    unittest.main()
