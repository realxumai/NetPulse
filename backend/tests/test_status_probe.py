"""门控与 ICMP 通道的离线判据（V7 §10.1、§15.11.2、§二十六）。

**不发任何真实包**：`ping_once` 与单发 SNMP GET 都从参数注入。
这里守的是四条不能靠「看起来对」的规则：

1. ICMP 只许降级——它通过不能掩盖 SNMP 不通，它关闭时 `icmp_ok` 必须是 `None`
   而不是 `False`（「没试」与「试了不通」混起来，界面就会把两类设备画成一样的）；
2. 自检第 3 项（回环）过不代表第 4 项（真实交换机）过；
3. 负载的行选择**不猜**：多行时不随便挑一行当作「整机负载」；
4. `LOAD_POLL_ENABLED` 默认**开**（2026-10-29 拍板，§26.8），显式设 0 时一个包都不发。
"""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

from netpulse import icmp_probe
from netpulse import status_probe as sp


class PingOnceTests(unittest.TestCase):
    def test_rtt_is_parsed_from_output(self):
        out = ("PING 10.0.0.1 (10.0.0.1) 56(84) bytes of data.\n"
               "64 bytes from 10.0.0.1: icmp_seq=1 ttl=255 time=0.512 ms\n")
        proc = mock.Mock(returncode=0, stdout=out, stderr="")
        result = icmp_probe.ping_once("10.0.0.1", runner=mock.Mock(return_value=proc))
        self.assertTrue(result.ok)
        self.assertEqual(result.rtt_ms, 1)

    def test_missing_rtt_is_none_not_zero(self):
        """**取不到 rtt 就不写 rtt**——写 0 会被读成「瞬间响应」。"""
        proc = mock.Mock(returncode=0, stdout="64 bytes from ...\n", stderr="")
        result = icmp_probe.ping_once("10.0.0.1", runner=mock.Mock(return_value=proc))
        self.assertTrue(result.ok)
        self.assertIsNone(result.rtt_ms)

    def test_nonzero_exit_is_failure(self):
        proc = mock.Mock(returncode=1, stdout="", stderr="")
        result = icmp_probe.ping_once("10.0.0.1", runner=mock.Mock(return_value=proc))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "exit=1")

    def test_timeout_is_failure_not_exception(self):
        runner = mock.Mock(side_effect=__import__("subprocess").TimeoutExpired("ping", 3))
        result = icmp_probe.ping_once("10.0.0.1", runner=runner)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "TimeoutExpired")

    def test_argv_is_a_list_and_bad_address_never_reaches_ping(self):
        """**argv 传参，永不拼 shell 字符串**。注入串在进 subprocess 前就被挡掉。"""
        runner = mock.Mock()
        result = icmp_probe.ping_once("10.0.0.1; rm -rf /", runner=runner)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "bad_address")
        runner.assert_not_called()

    def test_ping_runs_with_a_c_locale(self):
        """**回显必须是英文**。2026-10-29 实测本机 `LANG=zh_CN.utf8` 时 iputils 输出
        `时间=1.47 毫秒`，退出码照样是 0——不固定 locale 就是「ping 通了但 rtt 永远为空」，
        与「设备不回 rtt」在结果上分不开。"""
        proc = mock.Mock(returncode=0, stdout="", stderr="")
        runner = mock.Mock(return_value=proc)
        icmp_probe.ping_once("10.0.0.1", runner=runner)
        env = runner.call_args.kwargs["env"]
        self.assertEqual(env["LC_ALL"], "C")
        self.assertEqual(env["LANG"], "C")

    def test_valid_ip_accepts_ipv4_and_rejects_hostnames(self):
        self.assertEqual(icmp_probe.valid_ip(" 10.0.0.1 "), "10.0.0.1")
        self.assertIsNone(icmp_probe.valid_ip("switch-01"))
        self.assertIsNone(icmp_probe.valid_ip("-f"))


class SelfCheckTests(unittest.TestCase):
    def setUp(self):
        icmp_probe.reset_cache()
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("ICMP_PROBE_ENABLED", None)

    def tearDown(self):
        self.env.stop()
        icmp_probe.reset_cache()

    def test_env_off_wins(self):
        os.environ["ICMP_PROBE_ENABLED"] = "0"
        channel = icmp_probe.self_check(["10.0.0.1"])
        self.assertFalse(channel.enabled)
        self.assertEqual(channel.reason, "ICMP_PROBE_ENABLED=0")

    def test_missing_binary_disables(self):
        with mock.patch.object(icmp_probe, "PING_BIN", "/nonexistent/ping"):
            channel = icmp_probe.self_check(["10.0.0.1"])
        self.assertFalse(channel.enabled)
        self.assertEqual(channel.reason, "ping_binary_missing")

    def test_loopback_failure_disables(self):
        """回环都不通 = 二进制本身跑不起来，这一项失败可以直接否定。"""
        with mock.patch.object(icmp_probe, "ping_once",
                               return_value=icmp_probe.PingResult(False, None, "exit=1")):
            channel = icmp_probe.self_check(["10.0.0.1"])
        self.assertFalse(channel.enabled)
        self.assertEqual(channel.reason, "ping_binary_broken")

    def test_loopback_ok_but_switch_unreachable_disables(self):
        """**第 3 项过不代表第 4 项过**——回环不需要 cap，出网要靠网络策略。"""
        def fake(ip, **kwargs):
            ok = ip == "127.0.0.1"
            return icmp_probe.PingResult(ok, 1 if ok else None, None if ok else "exit=1")
        with mock.patch.object(icmp_probe, "ping_once", side_effect=fake):
            channel = icmp_probe.self_check(["10.0.0.1"])
        self.assertFalse(channel.enabled)
        self.assertEqual(channel.reason, "switch_unreachable")

    def test_one_reachable_sample_is_enough_and_stops_early(self):
        seen = []

        def fake(ip, **kwargs):
            seen.append(ip)
            ok = ip == "127.0.0.1" or ip == "10.0.0.2"
            return icmp_probe.PingResult(ok, 2 if ok else None, None if ok else "exit=1")
        with mock.patch.object(icmp_probe, "ping_once", side_effect=fake):
            channel = icmp_probe.self_check(["10.0.0.1", "10.0.0.2", "10.0.0.3"])
        self.assertTrue(channel.enabled)
        self.assertIn("10.0.0.2", seen)
        self.assertNotIn("10.0.0.3", seen)

    def test_no_sample_keeps_channel_enabled_but_unverified(self):
        """没有样本设备时**不下否定结论**——只凭前三项分不清「本机能 ping」与「网络放行」。"""
        with mock.patch.object(icmp_probe, "ping_once",
                               return_value=icmp_probe.PingResult(True, 1, None)):
            channel = icmp_probe.self_check([])
        self.assertTrue(channel.enabled)
        self.assertEqual(channel.reason, "unverified_no_sample")

    def test_channel_singleton_caches_failure(self):
        with mock.patch.object(icmp_probe, "PING_BIN", "/nonexistent/ping"):
            first = icmp_probe.channel(["10.0.0.1"])
            second = icmp_probe.channel(["10.0.0.1"])
        self.assertIs(first, second)
        self.assertFalse(second.enabled)


class ChannelTests(unittest.TestCase):
    def test_disabled_channel_does_not_pretend_to_have_failed(self):
        channel = icmp_probe.Channel(False, "off")
        result = channel.ping("10.0.0.1")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "icmp_disabled")


class GateTests(unittest.TestCase):
    def _get(self, values):
        def fake(_credentials, oids, **kwargs):
            return {oid: values[oid] for oid in oids if oid in values}
        return fake

    def _channel(self, ok):
        channel = icmp_probe.Channel(True)
        channel.ping = lambda ip: icmp_probe.PingResult(ok, 3 if ok else None,
                                                        None if ok else "exit=1")
        return channel

    def test_snmp_ok_is_online_even_when_icmp_fails(self):
        """**主判据是 SNMP**：禁 ICMP 的现场交换机不能被画成不可达。"""
        result = sp.gate({"ip_address": "10.0.0.1"}, icmp=self._channel(False),
                         get_fn=self._get({sp.SYS_UPTIME: "123456"}))
        self.assertEqual(result.state, sp.STATE_ONLINE)
        self.assertTrue(result.passed)
        self.assertEqual(result.uptime_seconds, 1234)
        self.assertIsNone(result.last_error)

    def test_icmp_ok_but_snmp_down_is_snmp_down(self):
        result = sp.gate({"ip_address": "10.0.0.1"}, icmp=self._channel(True),
                         get_fn=self._get({}))
        self.assertEqual(result.state, sp.STATE_SNMP_DOWN)
        self.assertEqual(result.reason, "unreachable_snmp")
        self.assertFalse(result.passed)

    def test_both_down_is_unreachable(self):
        result = sp.gate({"ip_address": "10.0.0.1"}, icmp=self._channel(False),
                         get_fn=self._get({}))
        self.assertEqual(result.state, sp.STATE_UNREACHABLE)
        self.assertEqual(result.reason, "unreachable")

    def test_both_down_records_both_channel_errors(self):
        """`last_error` 只写 `icmp_failed` 会把 SNMP 那半边丢掉（2026-10-30，A6）。

        事后归因时这两种情形长得一样，而处置完全不同：只有 ICMP 不通
        → 可能只是禁 ping；两个都不通 → 设备真的不在。少了后半句，
        2026-10-30 分诊 13 台时只能靠事后补查 uptime 才分辨得出。
        """
        result = sp.gate({"ip_address": "10.0.0.1"}, icmp=self._channel(False),
                         get_fn=self._get({}))
        self.assertIn("icmp_failed", result.last_error)
        self.assertIn("snmp_get_failed", result.last_error)

    def test_icmp_disabled_leaves_icmp_ok_none(self):
        """「没试」与「试了不通」必须能分开——否则文案分不清关机与 ICMP 被禁。"""
        result = sp.gate({"ip_address": "10.0.0.1"},
                         icmp=icmp_probe.Channel(False, "off"),
                         get_fn=self._get({}))
        self.assertEqual(result.state, sp.STATE_UNREACHABLE)
        self.assertIsNone(result.icmp_ok)

    def test_unconfigured_is_a_config_error_not_a_device_fault(self):
        result = sp.unconfigured("没有可用 SNMP 凭证")
        self.assertEqual(result.state, sp.STATE_UNCONFIGURED)
        self.assertFalse(result.passed)
        self.assertIsNone(result.reason)

    def test_unparsable_uptime_is_none_not_zero(self):
        result = sp.gate({"ip_address": "10.0.0.1"}, icmp=self._channel(True),
                         get_fn=self._get({sp.SYS_UPTIME: "No Such Instance"}))
        # 字典里有键但值不可解析：仍算 SNMP 通，但 uptime 留 None。
        self.assertEqual(result.state, sp.STATE_ONLINE)
        self.assertIsNone(result.uptime_seconds)


class LoadTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("LOAD_POLL_ENABLED", None)

    def tearDown(self):
        self.env.stop()

    def test_off_wins_and_sends_no_packet(self):
        """显式设 0 时**一个包都不发**——离线夹具与批量写库靠的就是这一条。"""
        os.environ["LOAD_POLL_ENABLED"] = "0"
        walker = mock.Mock()
        result = sp.read_load({"ip_address": "10.0.0.1"}, walk_fn=walker)
        self.assertFalse(result["enabled"])
        self.assertIsNone(result["cpu"])
        self.assertIsNone(result["mem"])
        self.assertEqual(result["reason"], "load_poll_disabled")
        walker.assert_not_called()

    def test_enabled_by_default(self):
        """默认值本身就是拍板结果（§15.11.1 三关已过 → §26.8 默认 1），钉住防回退。"""
        self.assertTrue(sp.load_poll_enabled())

    def test_pct_rejects_out_of_range_and_text(self):
        self.assertEqual(sp._pct("37"), 37)
        self.assertEqual(sp._pct("0"), 0)
        self.assertIsNone(sp._pct("101"))
        self.assertIsNone(sp._pct("-1"))
        self.assertIsNone(sp._pct("abc"))
        self.assertIsNone(sp._pct(None))

    def test_single_row_is_chosen(self):
        self.assertEqual(sp.pick_entity_row({9: 12}, {9: 40}), 9)

    def test_multiple_rows_without_preference_returns_none(self):
        """**不猜**：随便挑一行会让框式机的「整机负载」变成某块板卡的负载。"""
        self.assertIsNone(sp.pick_entity_row({9: 12, 10: 30}, {9: 40, 10: 55}))

    def test_preferred_row_wins(self):
        self.assertEqual(sp.pick_entity_row({9: 12, 10: 30}, {9: 40, 10: 55},
                                            preferred=10), 10)

    def test_row_with_only_one_column_does_not_qualify(self):
        self.assertIsNone(sp.pick_entity_row({9: 12, 10: None}, {9: None, 10: 55}))

    def test_all_zero_rows_do_not_count_as_candidates(self):
        """**电源/风扇/端口行一律回 0**（MIB 原文：这是「该实体的 CPU 使用率」，
        没有 CPU 的实体自然是 0）。2026-10-29 实测 S5735S 的 chassis 行就是 0/0，
        只有 `entPhysicalClass=9` 的 MPU 行有读数——把 0 当候选会选中 chassis，
        于是「满负载的交换机显示 0%」。"""
        cpu = {67108867: 0, 67108869: 0, 67108873: 5}
        mem = {67108867: 0, 67108869: 0, 67108873: 13}
        self.assertEqual(sp.pick_entity_row(cpu, mem), 67108873)

    def test_chassis_preference_is_ignored_when_that_row_reports_zero(self):
        cpu = {67108867: 0, 67108873: 5}
        mem = {67108867: 0, 67108873: 13}
        self.assertEqual(sp.pick_entity_row(cpu, mem, preferred=67108867), 67108873)

    def test_chassis_switch_with_multiple_boards_returns_none(self):
        """S12700E-4 实测：LPU/MPU/SFU 六块板各回各的负载，**没有「整机」这一行**。
        挑一块当整机得到的数字看起来合理但是错的，所以宁可不显示。"""
        cpu = {67371017: 13, 67633161: 19, 68419593: 12,
               68681737: 7, 68943881: 5, 69206025: 5}
        mem = {67371017: 24, 67633161: 25, 68419593: 12,
               68681737: 12, 68943881: 4, 69206025: 4}
        self.assertIsNone(sp.pick_entity_row(cpu, mem))

    def test_2011_tree_is_tried_first_and_56813_is_only_a_fallback(self):
        """两棵树**互斥**（全网 77 台逐台探过：23 台在 2011、54 台在 56813、0 台都有）。
        所以是「第一棵有行就用第一棵」，不是「合并两棵树」——合并会在将来的
        某台设备上把两套读数混成一行。"""
        os.environ["LOAD_POLL_ENABLED"] = "1"
        calls = []

        def walker(_creds, _ud, base, **_kw):
            calls.append(base)
            if ".2011." in base:
                return [], {"completed": True}
            return ([(base + ".9", "30" if base.endswith(".5") else "60")],
                    {"completed": True})

        result = sp.read_load({"ip_address": "10.0.0.1"}, walk_fn=walker)
        self.assertEqual(result["cpu"], 30)
        self.assertEqual(result["mem"], 60)
        self.assertTrue(any(".2011." in base for base in calls))
        self.assertTrue(any(".56813." in base for base in calls))

    def test_both_trees_empty_is_no_rows_not_zero(self):
        os.environ["LOAD_POLL_ENABLED"] = "1"

        def walker(_creds, _ud, base, **_kw):
            return [], {"completed": True}

        result = sp.read_load({"ip_address": "10.0.0.1"}, walk_fn=walker)
        self.assertIsNone(result["cpu"])
        self.assertIsNone(result["mem"])
        self.assertEqual(result["reason"], "no_rows")


class LoadCadenceTests(unittest.TestCase):
    """§26.6 的负载读节奏（阶段 P4）。两条都没法靠真机看出来：

    - 「每轮全读」与「每 N 轮读」的差别只表现为整轮慢了一点，而 `T_round`
      本来就在抖。W2-1 刚把旁路列按档位降频、整轮从 176.7 秒压到 60.7~69.7 秒，
      把两列每轮的读加回 77 台就是往回走，而日志里没有任何一行会说这件事。
    - 「取不到轮次号时读不读」要等 Redis 抖那天才发现，而且界面上一切正常。
    """

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("LOAD_POLL_EVERY", None)

    def tearDown(self):
        self.env.stop()

    def test_default_is_ten_rounds(self):
        self.assertEqual(sp.load_every_rounds(), sp.LOAD_EVERY_ROUNDS_DEFAULT)
        self.assertEqual(sp.LOAD_EVERY_ROUNDS_DEFAULT, 10)

    def test_env_override_and_garbage_falls_back_to_default(self):
        """环境变量写错**不许把采集轮打崩**，也不许静默变成「每轮都读」。"""
        os.environ["LOAD_POLL_EVERY"] = "3"
        self.assertEqual(sp.load_every_rounds(), 3)
        for bad in ("", "abc", "0.5", "1e3"):
            os.environ["LOAD_POLL_EVERY"] = bad
            self.assertEqual(sp.load_every_rounds(), 10, f"{bad!r} 应回落默认")
        # 0 与负数不是「永远不读」：按 max(1, ·) 当成每轮读，行为可由开关关掉。
        for low in ("0", "-2"):
            os.environ["LOAD_POLL_EVERY"] = low
            self.assertEqual(sp.load_every_rounds(), 1, f"{low!r} 应夹到 1")

    def test_stagger_uses_the_side_column_pattern(self):
        """`round_no % N == switch_id % N`，与 §4.3.9 的档位**同一个式子**。"""
        os.environ["LOAD_POLL_EVERY"] = "5"
        for round_no in (5, 6, 13):
            due = [sid for sid in range(1, 11) if sp.load_rounds_due(round_no, sid)]
            self.assertEqual(due, [sid for sid in range(1, 11)
                                   if sid % 5 == round_no % 5])

    def test_each_switch_is_due_exactly_once_per_interval(self):
        """77 台 × 连续 10 轮，到点次数总和必须恰好 77——不多读也不漏读。"""
        os.environ["LOAD_POLL_EVERY"] = "10"
        ids = list(range(1, 78))
        total = sum(sum(1 for sid in ids if sp.load_rounds_due(round_no, sid))
                    for round_no in range(1, 11))
        self.assertEqual(total, len(ids))
        # 每一轮都有台到点（不会出现「这一轮谁都不读」的空档）
        for round_no in range(1, 11):
            self.assertGreater(sum(1 for sid in ids if sp.load_rounds_due(round_no, sid)), 0)

    def test_a_missing_round_number_reads_nothing(self):
        """取不到号宁可不读：退化成「每轮全读」是把降频反着做。"""
        os.environ["LOAD_POLL_EVERY"] = "1"       # 最激进的档位也不能绕过这个判据
        self.assertFalse(sp.load_rounds_due(None, 3))

    def test_every_one_reads_every_switch(self):
        os.environ["LOAD_POLL_EVERY"] = "1"
        self.assertTrue(all(sp.load_rounds_due(4, sid) for sid in (1, 2, 77)))


if __name__ == "__main__":
    unittest.main()


class SnmpCredentialGapTests(unittest.TestCase):
    """§26.3 的「未配置采集凭证」判据。判的是采集真正会用的解析快照。"""

    def _switch(self, **kwargs):
        base = dict(snmp_version="v2c", snmp_community_encrypted="x",
                    snmp_v3_user=None, snmp_auth_protocol=None,
                    snmp_auth_key_encrypted=None,
                    snmp_priv_protocol=None, snmp_priv_key_encrypted=None)
        base.update(kwargs)
        return SimpleNamespace(**base)

    def test_v2c_only_needs_a_community(self):
        self.assertIsNone(sp.snmp_credential_gap(self._switch()))
        self.assertEqual(sp.snmp_credential_gap(self._switch(snmp_community_encrypted=None)),
                         "snmp_community_encrypted 为空")

    def test_v3_needs_user_auth_and_priv_pair(self):
        self.assertEqual(sp.snmp_credential_gap(self._switch(snmp_version="v3")),
                         "snmp_v3_user 为空")
        self.assertEqual(sp.snmp_credential_gap(self._switch(
            snmp_version="v3", snmp_v3_user="u1")), "snmp_auth_protocol 为空")
        self.assertEqual(sp.snmp_credential_gap(self._switch(
            snmp_version="v3", snmp_v3_user="u1", snmp_auth_protocol="SHA")),
            "snmp_auth_key_encrypted 为空")
        self.assertEqual(sp.snmp_credential_gap(self._switch(
            snmp_version="v3", snmp_v3_user="u1", snmp_auth_protocol="SHA",
            snmp_auth_key_encrypted="x", snmp_priv_protocol="AES-128")),
            "snmp_priv_key_encrypted 为空")
        # 认证 + 加密全齐：齐了
        self.assertIsNone(sp.snmp_credential_gap(self._switch(
            snmp_version="v3", snmp_v3_user="u1", snmp_auth_protocol="SHA",
            snmp_auth_key_encrypted="x", snmp_priv_protocol="AES-128",
            snmp_priv_key_encrypted="y")))
        # 只认证不加密（authPriv 之外的合法组合）：也算齐
        self.assertIsNone(sp.snmp_credential_gap(self._switch(
            snmp_version="v3", snmp_v3_user="u1", snmp_auth_protocol="SHA",
            snmp_auth_key_encrypted="x")))

    def test_version_defaults_to_v2c_when_blank(self):
        self.assertEqual(
            sp.snmp_credential_gap(self._switch(snmp_version=None,
                                                           snmp_community_encrypted=None)),
            "snmp_community_encrypted 为空")
