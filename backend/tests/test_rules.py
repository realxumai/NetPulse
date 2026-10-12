import unittest

from netpulse.barrier import CollectRound, RoundBusy, RoundGate
from netpulse.capacity import schedule_gap, within_period
from netpulse.checks import (
    AUTH_PROTOCOLS,
    MAC_SOURCES,
    MAC_SOURCES_VIA_SNMP,
    MAC_SOURCE_UNKNOWN,
    PRIV_PROTOCOLS,
    SNMP_VERSIONS,
    SSH_DISABLED_ALGORITHMS,
    SSH_KEX_ALGORITHMS,
    USM_KEY_MIN,
    derive_security_level,
    require_enum,
    require_min_chars,
)
from netpulse.circuit import backoff_seconds, circuit_open, next_fail_count
from netpulse.errors import ApiError
from netpulse.fingerprint import request_fingerprint
from netpulse.guard import chosen_action, may_block, phase1_enforce_jobs
from netpulse.mac import normalize_mac
from netpulse.settlement import LedgerRow, PortState, Sighting, offline_miss_rounds, settle, touch_last_collect
from netpulse.sign import sign
from netpulse.snmp_source import (
    CollectionNotReady,
    MacSource,
    cli_fallback,
    probe,
    probe_pending,
)
from netpulse.wizard import w_init


class MacTests(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(normalize_mac("AA-BB-CC-DD-EE-FF"), "aa:bb:cc:dd:ee:ff")
        self.assertEqual(normalize_mac("aabb.ccdd.eeff"), "aa:bb:cc:dd:ee:ff")
        self.assertEqual(normalize_mac("aa:bb:cc:dd:ee:ff"), "aa:bb:cc:dd:ee:ff")

    def test_reject(self):
        with self.assertRaises(ValueError):
            normalize_mac("zz:bb:cc:dd:ee:ff")


class FingerprintTests(unittest.TestCase):
    def test_put_status_changes_hash(self):
        mac = "AA-BB-CC-DD-EE-FF"
        path = "/api/v1/external/whitelists/aa:bb:cc:dd:ee:ff/status"
        opened = request_fingerprint("put", path, mac, "ACTIVE")
        stopped = request_fingerprint("PUT", path, mac, "disabled")
        self.assertEqual(len(opened), 64)
        self.assertNotEqual(opened, stopped)
        self.assertEqual(opened, request_fingerprint("PUT", path, "aa:bb:cc:dd:ee:ff", "active"))

    def test_signature_covers_body(self):
        one = sign(b"k", "POST", "/api/v1/external/whitelists", "1789045945", "n", b"{}")
        two = sign(b"k", "POST", "/api/v1/external/whitelists", "1789045945", "n", b'{"a":1}')
        self.assertNotEqual(one, two)


class GuardTests(unittest.TestCase):
    def test_only_user_can_block(self):
        self.assertTrue(may_block("user"))
        for role in ("unknown", "uplink", "trusted", "phone", "ap"):
            self.assertFalse(may_block(role))
            self.assertEqual(chosen_action(role, "shutdown", suspect_cascade=False, mac_flap=False, suppressed=False), "alert")

    def test_default_and_phase1(self):
        self.assertEqual(chosen_action("user", None, suspect_cascade=False, mac_flap=False, suppressed=False), "alert")
        self.assertEqual(chosen_action("user", "shutdown", suspect_cascade=True, mac_flap=False, suppressed=False), "alert")
        self.assertEqual(phase1_enforce_jobs(), [])


class CircuitTests(unittest.TestCase):
    def test_drop_does_not_move_the_count(self):
        self.assertEqual(next_fail_count(2, "drop"), 2)
        self.assertEqual(next_fail_count(4, "failure"), 5)
        self.assertTrue(circuit_open(5))
        self.assertFalse(circuit_open(4))
        self.assertEqual(next_fail_count(5, "success"), 0)

    def test_backoff(self):
        self.assertEqual(backoff_seconds(60, 0), 60)
        self.assertEqual(backoff_seconds(60, 1), 120)
        self.assertEqual(backoff_seconds(60, 10), 15 * 60)


class WizardTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(w_init(20, 60), 8)
        self.assertEqual(w_init(50, 60), 18)
        self.assertEqual(w_init(200, 90), 48)

    def test_gap_uses_given_times(self):
        self.assertEqual(schedule_gap([10, 20], 2), 15)
        self.assertTrue(within_period([10, 20], 60, 2))
        self.assertFalse(within_period([10, 20], 10, 2))
        with self.assertRaises(ValueError):
            schedule_gap([], 1)


class SettlementTests(unittest.TestCase):
    def test_thresholds(self):
        self.assertEqual(offline_miss_rounds(60), 6)
        self.assertEqual(offline_miss_rounds(90), 5)
        self.assertEqual(offline_miss_rounds(120), 4)

    def test_absent_on_success_increments_once(self):
        row = LedgerRow(mac="aa:bb:cc:dd:ee:01", current_switch_id=1, miss_rounds=5, status="online")
        out = settle([row], [], {1}, period_sec=60)
        self.assertEqual(out.rows[row.mac].miss_rounds, 6)
        self.assertEqual(out.rows[row.mac].status, "offline")
        self.assertEqual(out.history[0]["change_type"], "disappear")

    def test_failed_switch_does_not_age_or_refresh(self):
        row = LedgerRow(mac="aa:bb:cc:dd:ee:01", current_switch_id=1, miss_rounds=2)
        out = settle([row], [], set(), period_sec=60)
        self.assertEqual(out.rows[row.mac].miss_rounds, 2)
        self.assertEqual(touch_last_collect({1: "failure", 2: "drop", 3: "timeout", 4: "circuit", 5: "success"}), {5})

    def test_flap_does_not_move_or_enforce(self):
        row = LedgerRow(mac="aa:bb:cc:dd:ee:02", current_switch_id=1, current_port_ifindex=5, current_port_name="GE0/0/5")
        seen = [
            Sighting(1, 5, "GE0/0/5", "user", row.mac),
            Sighting(2, 6, "GE0/0/6", "user", row.mac),
        ]
        out = settle([row], seen, {1, 2}, period_sec=60)
        got = out.rows[row.mac]
        self.assertEqual(got.miss_rounds, 0)
        self.assertEqual(got.current_port_ifindex, 5)
        self.assertEqual(out.events[0]["event_type"], "mac_flap")
        self.assertFalse(any(event["enqueue_enforce"] for event in out.events))

    def test_whitelist_skips_unauthorized(self):
        mac = "aa:bb:cc:dd:ee:03"
        seen = [Sighting(1, 5, "GE0/0/5", "user", mac)]
        out = settle([], seen, {1}, period_sec=60, whitelisted={mac})
        self.assertEqual(out.history[0]["change_type"], "appear")
        self.assertEqual(out.events, [])

    def test_cascade_clears_at_threshold(self):
        macs = [f"aa:bb:cc:dd:ee:{i:02x}" for i in range(5)]
        seen = [Sighting(1, 5, "GE0/0/5", "user", mac) for mac in macs]
        ports = [PortState(1, 5, "user", mac_count_threshold=5, suspect_cascade=True)]
        out = settle([], seen, {1}, period_sec=60, whitelisted=set(macs), ports=ports)
        self.assertFalse(out.cascade[(1, 5)])
        seen.append(Sighting(1, 5, "GE0/0/5", "user", "aa:bb:cc:dd:ee:10"))
        out = settle([], seen, {1}, period_sec=60, whitelisted=set(macs), ports=ports)
        self.assertTrue(out.cascade[(1, 5)])


class BarrierTests(unittest.TestCase):
    def test_gate_waits_and_circuit_is_terminal(self):
        gate = RoundGate()
        first = gate.start("r1", {1, 2, 3}, already_open={3})
        self.assertEqual(first.outcomes[3], "circuit")
        first.mark(1, "success")
        with self.assertRaises(RoundBusy):
            gate.start("r2", {1})
        self.assertFalse(first.ready())
        first.mark(2, "drop")
        self.assertTrue(first.ready())
        self.assertEqual(first.success_ids(), {1})
        gate.start("r2", {1})

    def test_running_is_not_a_terminal(self):
        rnd = CollectRound("r", {1}, set())
        with self.assertRaises(ValueError):
            rnd.mark(1, "running")


class SourceTests(unittest.TestCase):
    def test_closed_until_samples(self):
        with self.assertRaises(CollectionNotReady):
            MacSource().walk(1)
        with self.assertRaises(CollectionNotReady):
            cli_fallback("display mac-address")

    def test_probe_also_refuses_until_samples(self):
        """探测和采集共用同一个开关。一期不连设备，探测也不例外。"""
        with self.assertRaises(CollectionNotReady):
            probe(1, {})
        # 还没探测出来的设备就该记 unknown，不能预设为 snmp
        self.assertEqual(probe_pending(1), MAC_SOURCE_UNKNOWN)


class MacSourceRuleTests(unittest.TestCase):
    """MAC 采集路径的枚举与 KEX 白名单。见 V7 §4.3.1、§9、§16。"""

    def test_mac_source_enum(self):
        # 三级：标准 Q-BRIDGE、华为私有 hwdbDynFdbTable、CLI。见 V7 §4.3.1
        self.assertEqual(MAC_SOURCES, frozenset({"unknown", "snmp", "snmp_l2mam", "cli"}))
        # 默认值必须在枚举里，且不是 snmp
        self.assertIn(MAC_SOURCE_UNKNOWN, MAC_SOURCES)
        self.assertNotEqual(MAC_SOURCE_UNKNOWN, "snmp")
        for value in MAC_SOURCES:
            require_enum("mac_source", value, MAC_SOURCES)
        with self.assertRaises(ApiError):
            require_enum("mac_source", "netconf", MAC_SOURCES)

    def test_k_i_only_depends_on_whether_snmp_is_used(self):
        """snmp 与 snmp_l2mam 都不占 SSH，K_i 只看是否走 SNMP。见 V7 §2.2。"""
        self.assertEqual(MAC_SOURCES_VIA_SNMP, frozenset({"snmp", "snmp_l2mam"}))
        for value in MAC_SOURCES:
            self.assertEqual(value in MAC_SOURCES_VIA_SNMP, value.startswith("snmp"))

    def test_l2mam_index_layout(self):
        """hwdbDynFdbTable 索引 = MAC6 + VLAN + VSI 名长度 + VSI 名。见 vendor/mibs/README.md。"""
        from netpulse.mac_probe import _decode_l2mam_index

        mac, vlan, vsi = _decode_l2mam_index("0.13.129.13.25.180.192.1.48")
        self.assertEqual(mac, "00:0d:81:0d:19:b4")
        self.assertEqual(vlan, 192)
        self.assertEqual(vsi, "0")
        # MAC 不带长度前缀：第 0 段就是 MAC 第一个字节
        mac2, vlan2, _ = _decode_l2mam_index("8.58.136.109.165.38.192.1.48")
        self.assertEqual(mac2, "08:3a:88:6d:a5:26")
        self.assertEqual(vlan2, 192)
        # 段数不对、出现 >255 的八位组，都要拒绝而不是硬解
        self.assertIsNone(_decode_l2mam_index("0.13.129.13.25.180.192"))
        self.assertIsNone(_decode_l2mam_index("0.4.95.168.231.221.300.1.48.9"))

    def test_kex_list_strong_first_and_weakest_disabled(self):
        strong = {"diffie-hellman-group14-sha256",
                  "diffie-hellman-group-exchange-sha256",
                  "ecdh-sha2-nistp256"}
        weak = {"diffie-hellman-group14-sha1",
                "diffie-hellman-group-exchange-sha1"}
        # 强算法必须排在弱算法前面，新设备才不会退到 SHA-1 那两个
        self.assertTrue(weak.issubset(set(SSH_KEX_ALGORITHMS)))
        self.assertLess(max(SSH_KEX_ALGORITHMS.index(a) for a in strong),
                        min(SSH_KEX_ALGORITHMS.index(a) for a in weak))
        # 现场 V200R010 只提供这两个弱算法，不能不在白名单里
        self.assertIn("diffie-hellman-group-exchange-sha1", SSH_KEX_ALGORITHMS)
        self.assertIn("diffie-hellman-group14-sha1", SSH_KEX_ALGORITHMS)
        # 1024 位的两项不因设备需要而放开
        self.assertIn("ssh-dss", SSH_DISABLED_ALGORITHMS)
        self.assertIn("diffie-hellman-group1-sha1", SSH_DISABLED_ALGORITHMS)
        self.assertFalse(set(SSH_KEX_ALGORITHMS) & set(SSH_DISABLED_ALGORITHMS))

    def test_locked_paramiko_can_talk_to_site_device(self):
        """锁 paramiko 3.5.1 的理由：4.x/5.x 的 KEX 表与现场设备交集为空。"""
        import paramiko

        available = set(paramiko.Transport._kex_info)
        for algorithm in SSH_KEX_ALGORITHMS:
            self.assertIn(algorithm, available, f"{algorithm} 不在锁定的 paramiko 里")
        # 现场设备只提供这两个，锁定的版本必须都有，否则连不上
        for algorithm in ("diffie-hellman-group-exchange-sha1", "diffie-hellman-group14-sha1"):
            self.assertIn(algorithm, available)


class CredentialTests(unittest.TestCase):
    """凭证档案的版本与算法规则。见 V7 §7.6.9。"""

    def test_security_level_is_derived(self):
        self.assertEqual(derive_security_level(None, None), "noAuthNoPriv")
        self.assertEqual(derive_security_level("SHA", None), "authNoPriv")
        self.assertEqual(derive_security_level("MD5", "AES-128"), "authPriv")
        self.assertEqual(derive_security_level("SHA", "DES"), "authPriv")

    def test_privacy_without_auth_is_rejected(self):
        with self.assertRaises(ApiError) as caught:
            derive_security_level(None, "AES-128")
        self.assertEqual(caught.exception.status, 400)
        self.assertEqual(caught.exception.message, "snmp_auth_protocol")

    def test_algorithms_are_the_intersection_not_the_library(self):
        # PySNMP 有 SHA-2 系列，华为 authentication-mode 只有 md5 / sha，这里不开放
        for rejected in ("SHA-224", "SHA-256", "SHA-512", "sha"):
            with self.assertRaises(ApiError):
                require_enum("snmp_auth_protocol", rejected, AUTH_PROTOCOLS)
        self.assertEqual(AUTH_PROTOCOLS, frozenset({"MD5", "SHA"}))
        for rejected in ("AES", "aes128", "AES-128-CFB", "3DES168"):
            with self.assertRaises(ApiError):
                require_enum("snmp_priv_protocol", rejected, PRIV_PROTOCOLS)
        self.assertEqual(
            PRIV_PROTOCOLS, frozenset({"DES", "3DES", "AES-128", "AES-192", "AES-256"})
        )

    def test_versions(self):
        for good in ("v1", "v2c", "v3"):
            require_enum("snmp_version", good, SNMP_VERSIONS)
        for bad in ("v4", "2c", "V3", "snmpv3"):
            with self.assertRaises(ApiError):
                require_enum("snmp_version", bad, SNMP_VERSIONS)

    def test_usm_key_minimum_length(self):
        require_min_chars("snmp_auth_key", "12345678", USM_KEY_MIN)
        require_min_chars("snmp_auth_key", None, USM_KEY_MIN)
        with self.assertRaises(ApiError):
            require_min_chars("snmp_auth_key", "1234567", USM_KEY_MIN)
        with self.assertRaises(ApiError):
            require_min_chars("snmp_priv_key", "short", USM_KEY_MIN)

    def test_mapping_table_matches_locked_pysnmp(self):
        # 表里的 OID 必须与 vendor/wheels 锁定版本 pysnmp 的常量一致，见 §7.6.9.5
        import pysnmp.hlapi.v3arch.asyncio as hlapi

        expected = {
            "MD5": ("usmHMACMD5AuthProtocol", "1.3.6.1.6.3.10.1.1.2"),
            "SHA": ("usmHMACSHAAuthProtocol", "1.3.6.1.6.3.10.1.1.3"),
        }
        for name, (const, oid) in expected.items():
            self.assertEqual(".".join(str(part) for part in getattr(hlapi, const)), oid)
        priv = {
            "DES": ("usmDESPrivProtocol", "1.3.6.1.6.3.10.1.2.2"),
            "3DES": ("usm3DESEDEPrivProtocol", "1.3.6.1.6.3.10.1.2.3"),
            "AES-128": ("usmAesCfb128Protocol", "1.3.6.1.6.3.10.1.2.4"),
        }
        for name, (const, oid) in priv.items():
            self.assertEqual(".".join(str(part) for part in getattr(hlapi, const)), oid, name)
        # AES-192 / AES-256 的 OID 族在 §15.1 实测前没有定论，只确认 PySNMP 四个常量都在
        for const in (
            "usmAesCfb192Protocol",
            "usmAesCfb256Protocol",
            "usmAesBlumenthalCfb192Protocol",
            "usmAesBlumenthalCfb256Protocol",
        ):
            self.assertTrue(hasattr(hlapi, const), const)


if __name__ == "__main__":
    unittest.main()
