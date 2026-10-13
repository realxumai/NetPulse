import os
import unittest

from netpulse.barrier import CollectRound, RoundBusy, RoundGate
from netpulse.capacity import schedule_gap, within_period
from netpulse.collect_shell import snmp_enabled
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


def _fake_pysnmp_asyncio(engine_cls, transport_cls, cmd):
    """造一个只含 walk_column 用到的那几个名字的 pysnmp 模块替身。"""
    import sys
    import types

    mod = types.ModuleType("pysnmp.hlapi.v3arch.asyncio")
    mod.ContextData = lambda: None
    mod.ObjectIdentity = lambda x: x
    mod.ObjectType = lambda x: x
    mod.SnmpEngine = engine_cls
    mod.UdpTransportTarget = transport_cls
    mod.bulk_cmd = cmd
    mod.next_cmd = cmd
    sys.modules["pysnmp.hlapi.v3arch.asyncio"] = mod
    return mod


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

    def test_sysdescr_model_comes_from_first_line(self):
        """型号取 sysDescr 第一行。

        用三台真机的实测原文当夹具，不靠想象出来的样本。见
        test/2026-10-12-device-verify/multi_switch_probe.json 与 report_data.json。
        """
        from netpulse.mac_probe import parse_sysdescr

        # 111 S5720-52P-LI-AC / V200R010C00SPC600（report_data.json 的完整原文）
        full = (
            "S5720-52P-LI-AC \r\n"
            "Huawei Versatile Routing Platform Software \r\n"
            " VRP (R) software,Version 5.170 (S5720 V200R010C00SPC600) \r\n"
            " Copyright (C) 2007 Huawei Technologies Co., Ltd."
        )
        self.assertEqual(parse_sysdescr(full), ("S5720-52P-LI-AC", "V200R010C00SPC600"))

        # 319 / 320：夹具里 sysDescr 被截断到 60 字符，第一行仍完整
        for model in ("S2700-18TP-EI-AC", "S5735S-S24T4X-XA"):
            text = f"{model} \r\nFutureMatrix Versatile Routing Platform Software \r\n VRP (R) software,Ver"
            got, _fw = parse_sysdescr(text)
            self.assertEqual(got, model, f"{model} 的型号抽错了")

    def test_sysdescr_firmware_regex_will_not_match_the_word_version(self):
        """「Version 5.170」里的 Version 不能被当成固件版本号。"""
        from netpulse.mac_probe import _FIRMWARE, parse_sysdescr

        self.assertIsNone(_FIRMWARE.search("VRP (R) software,Version 5.170"))
        self.assertEqual(_FIRMWARE.search("Version 5.170 (S5720 V200R010C00SPC600)").group(0),
                         "V200R010C00SPC600")
        # V100R006C05 这种更短的形态也要认
        self.assertEqual(_FIRMWARE.search("V100R006C05").group(0), "V100R006C05")
        # 认不出就是 None，不猜
        _, fw = parse_sysdescr("S5735S-S24T4X-XA\r\nSome FutureString 1.0")
        self.assertIsNone(fw)

    def test_sysdescr_returns_none_on_junk(self):
        """空值、乱码、超长行都不能产出型号，否则会把垃圾写进 switches.model。"""
        from netpulse.mac_probe import parse_sysdescr

        self.assertEqual(parse_sysdescr(""), (None, None))
        self.assertEqual(parse_sysdescr("   \r\n  \r\n"), (None, None))
        self.assertEqual(parse_sysdescr(None), (None, None))
        # agent 回了句错误信息，行又长 —— 宁可认不出
        self.assertEqual(parse_sysdescr("x" * 300)[0], None)

    def test_probe_disabled_keeps_collect_disabled(self):
        """探测开关默认开，周期采集开关默认关。**不许互相影响**。

        一期保持关闭的是周期采集（AGENTS.md 的 must），探测另开一个开关就是为了
        不把它一起打开——一开就会连带注册 60 秒一次的空转 collect_tick。
        """
        from netpulse.collect_shell import probe_enabled

        saved = dict(os.environ)
        try:
            os.environ.pop("SNMP_PROBE_ENABLED", None)
            os.environ.pop("SNMP_COLLECT_ENABLED", None)
            self.assertTrue(probe_enabled(), "探测默认开")
            self.assertFalse(snmp_enabled(), "周期采集默认关")

            os.environ["SNMP_COLLECT_ENABLED"] = "1"
            self.assertTrue(snmp_enabled())
            self.assertTrue(probe_enabled(), "打开采集不应关掉探测")

            os.environ["SNMP_PROBE_ENABLED"] = "0"
            self.assertFalse(probe_enabled(), "关掉探测不应顺带改采集")
            self.assertTrue(snmp_enabled())
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_walk_keeps_rows_from_a_cross_column_response(self):
        """GETBULK 的响应可能混进下一列，同包里的目标列行**不能一起丢掉**。

        现场 YunShan / V600R023C00SPC500 的 hwdbDynFdbTable 实测：
        第 4 个 GETBULK 包返回 64 个 varbind，只有 13 个在列 4，其余在列 8。
        天真的写法（拿整包最后一个当游标、末个不在前缀就 break）会把那 13 行丢掉，
        205 行读成 192 行——看起来就像「设备少报了 13 条 MAC」。
        """
        from netpulse.snmp_walk import split_by_column

        base = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"
        other = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.8"
        # 模拟现场那个响应：前 13 个在列 4，后 51 个跑到列 8
        packet = ([(f"{base}.36.50.174.228.106.120.{179+i}.0", str(25)) for i in range(13)]
                  + [(f"{other}.188.94.51.9.135.{86+i}.179.0", str(1)) for i in range(51)])
        inside = split_by_column(packet, base)
        self.assertEqual(len(inside), 13, "跨列包里的目标列行必须全部保留")
        self.assertTrue(all(o.startswith(base + ".") for o, _ in inside))
        # 游标要用**最后一个目标列**的 OID，不是整包最后一个
        self.assertEqual(inside[-1][0], f"{base}.36.50.174.228.106.120.191.0")

    def test_walk_column_filter_is_prefix_exact(self):
        """过滤要用「目标列 + 点」，不能只判 startswith(base)。"""
        from netpulse.snmp_walk import split_by_column

        base = "1.3.6.1.2.1.17.7.1.4.5.1.1"
        vbs = [(f"{base}.1", "1"),           # 列内，留
               (f"{base}0", "0"),           # 同前缀但不是子实例，去掉
               ("1.3.6.1.2.1.17.7.1.4.5.1.2.1", "9"),   # 下一列，去掉
               ("1.3.6.1.2.1.2.2.1.2.7", "GE0/0/7")]   # 无关子树，去掉
        self.assertEqual(split_by_column(vbs, base), [(f"{base}.1", "1")])

    def test_walk_rejects_unknown_method(self):
        """method 只认 bulk / next，写错了要立刻报错而不是静默走一条路。"""
        import asyncio

        from netpulse.snmp_walk import walk_column

        with self.assertRaises(ValueError):
            asyncio.run(walk_column({}, None, "1.2.3", method="whatever"))

    def test_walk_marks_a_timed_out_walk_as_incomplete(self):
        """**中途超时不能被当成整表。**

        现场实测抓到过：407 上一次 GETNEXT 只取到 47 行而整表约 205 行，
        单包超时被静默 break 掉了。把残表当整表，等于凭空造出一次
        「设备少报了 158 条 MAC」——与 §4.3.3 的跨列 bug 同一类后果，
        只是这次连 crossed_packets 都不会非零，更隐蔽。

        所以 completed 只在 stop_reason == "end_of_column" 时为真。
        """
        import asyncio
        import sys
        import types

        from netpulse import snmp_walk

        base = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"
        state = {"n": 0}

        class FakeEngine:
            def close_dispatcher(self):
                pass

        class FakeTransport:
            @staticmethod
            async def create(*a, **k):
                return object()

        async def fake_cmd(*a, **k):
            state["n"] += 1
            if state["n"] == 1:
                # 第 1 包正常给 3 行
                return None, None, 0, [
                    (f"{base}.1.2.3.4.5.6.179.0", "25"),
                    (f"{base}.1.2.3.4.5.7.179.0", "26"),
                    (f"{base}.1.2.3.4.5.8.179.0", "6")]
            raise asyncio.TimeoutError       # 第 2 包永远不返回

        sys.modules["pysnmp.hlapi.v3arch.asyncio"] = _fake_pysnmp_asyncio(
            FakeEngine, FakeTransport, fake_cmd)

        rows, rep = asyncio.run(
            snmp_walk.walk_column({"ip_address": "1.1.1.1"}, None, base,
                                  method="bulk", timeout=0.01))

        self.assertEqual(len(rows), 3, "超时前拿到的行仍然要交出去")
        self.assertFalse(rep["completed"], "**残表不能标成走完了**")
        self.assertEqual(rep["stop_reason"], "timeout")
        self.assertIn("0.01", rep["error"])

    def test_walk_reports_a_clean_end_as_completed(self):
        """正常到头时 completed 必须为真，否则上面那条测试就成了唯一路径。"""
        import asyncio
        import sys
        import types

        from netpulse import snmp_walk

        base = "1.3.6.1.2.1.17.7.1.4.5.1.1"
        # 第 1 包：3 行本列 + 1 行越到下一个列（**中途**跨列，设备后面还有本列的行）
        # 第 2 包：2 行本列
        # 第 3 包：整包都在别的列 -> 正常到头
        packets = [[(f"{base}.1", "100"), (f"{base}.2", "200"),
                    (f"{base}.3", "300"), ("1.3.6.1.2.1.17.7.1.4.5.1.2.1", "999")],
                   [(f"{base}.4", "400"), (f"{base}.5", "500")],
                   [("1.3.6.1.2.1.17.7.1.4.5.1.2.2", "999")]]
        state = {"n": 0}

        class FakeEngine:
            def close_dispatcher(self):
                pass

        class FakeTransport:
            @staticmethod
            async def create(*a, **k):
                return object()

        async def fake_cmd(*a, **k):
            i = state["n"]
            state["n"] += 1
            return None, None, 0, packets[i]

        sys.modules["pysnmp.hlapi.v3arch.asyncio"] = _fake_pysnmp_asyncio(
            FakeEngine, FakeTransport, fake_cmd)

        rows, rep = asyncio.run(
            snmp_walk.walk_column({"ip_address": "1.1.1.1"}, None, base,
                                  method="bulk"))
        self.assertEqual(len(rows), 5, "越列那个包里的本列行必须留下")
        self.assertTrue(rep["completed"])
        self.assertEqual(rep["stop_reason"], "end_of_column")
        self.assertEqual(rep["crossed_mid_walk"], 1, "中途跨列要报出来")

    def test_walk_does_not_count_the_tail_packet_as_a_crossing(self):
        """**最后一个包越过表尾是正常的，不是缺陷。**

        GETBULK 从最后一行起请求 N 个 varbind，设备照给，表尾之外的那些也在响应里。
        每次成功 walk 都必然有一次这样的越界。把它算进「跨列」，
        这个指标就恒 ≥1，等于没有指标——上一版就是这么废掉的。
        """
        import asyncio
        import sys
        import types

        from netpulse import snmp_walk

        base = "1.3.6.1.2.1.17.7.1.4.5.1.1"
        packets = [[(f"{base}.1", "100"), (f"{base}.2", "200"),
                    ("1.3.6.1.2.1.17.7.1.4.5.1.2.1", "999")],   # 越界，但后面没本列行了
                   [("1.3.6.1.2.1.17.7.1.4.5.1.2.2", "999")]]
        state = {"n": 0}

        class FakeEngine:
            def close_dispatcher(self):
                pass

        class FakeTransport:
            @staticmethod
            async def create(*a, **k):
                return object()

        async def fake_cmd(*a, **k):
            i = state["n"]
            state["n"] += 1
            return None, None, 0, packets[i]

        sys.modules["pysnmp.hlapi.v3arch.asyncio"] = _fake_pysnmp_asyncio(
            FakeEngine, FakeTransport, fake_cmd)

        rows, rep = asyncio.run(
            snmp_walk.walk_column({"ip_address": "1.1.1.1"}, None, base,
                                  method="bulk"))
        self.assertEqual(len(rows), 2)
        self.assertTrue(rep["completed"])
        self.assertEqual(rep["crossed_mid_walk"], 0,
                         "表尾越界不是中途跨列，不该报出来")

    def test_l2mam_index_layout(self):
        """hwdbDynFdbTable 索引 = MAC6 + VLAN + VSI 名长度 + VSI 名。见 vendor/mibs/README.md。

        **段数随 VSI 名长度变**：V200 的 VSI 名是单字符 '0'，共 9 段；
        V600（YunShan）的 VSI 名为空，共 8 段。写死段数会让 V600 的行全部解不出来，
        「192 行」被当成「空表」，而空表语义会把在线终端打成离线。见 §4.3.2。
        """
        from netpulse.mac_probe import _decode_l2mam_index

        # 9 段：VSI 名长度 1，内容 ASCII 48 = '0'（V200 实测）
        mac, vlan, vsi = _decode_l2mam_index("0.13.129.13.25.180.192.1.48")
        self.assertEqual(mac, "00:0d:81:0d:19:b4")
        self.assertEqual(vlan, 192)
        self.assertEqual(vsi, "0")

        # 8 段：VSI 名长度 0，即空（V600 YunShan 实测，CLI 侧显示 179/-/-）
        mac2, vlan2, vsi2 = _decode_l2mam_index("36.50.174.228.106.120.179.0")
        self.assertEqual(mac2, "24:32:ae:e4:6a:78")
        self.assertEqual(vlan2, 179)
        self.assertEqual(vsi2, "")

        # MAC 不带长度前缀：第 0 段就是 MAC 第一个字节，不是长度
        mac3, vlan3, _ = _decode_l2mam_index("8.58.136.109.165.38.192.1.48")
        self.assertEqual(mac3, "08:3a:88:6d:a5:26")
        self.assertEqual(vlan3, 192)

        # 长度段自己占一段：只给 7 段必须拒绝，而不是把 VLAN 当成 VSI 长度
        self.assertIsNone(_decode_l2mam_index("0.13.129.13.25.180.192"))
        # 声明了长度但字节不够，属于索引被截断，必须拒绝
        self.assertIsNone(_decode_l2mam_index("0.13.129.13.25.180.192.1"))
        # 段值超出 0..255
        self.assertIsNone(_decode_l2mam_index("0.4.95.168.231.221.300.1.48.9"))

    def test_l2mam_index_accepts_both_vsi_arities(self):
        """VSI 名长度 0 与 1 都要能解，且不能互相串味。"""
        from netpulse.mac_probe import _decode_l2mam_index

        # 同一条 MAC，只差 VSI 名长度
        a = _decode_l2mam_index("1.2.3.4.5.6.100.0")
        b = _decode_l2mam_index("1.2.3.4.5.6.100.1.65")
        self.assertEqual(a, ("01:02:03:04:05:06", 100, ""))
        self.assertEqual(b, ("01:02:03:04:05:06", 100, "A"))
        # MAC 6 + VLAN + 长度 + 2 字节
        self.assertEqual(
            _decode_l2mam_index("1.2.3.4.5.6.200.2.65.66"),
            ("01:02:03:04:05:06", 200, "AB"))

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
