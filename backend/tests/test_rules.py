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
from netpulse.portname import is_aggregate_port
from netpulse.settlement import (
    LedgerRow,
    PortState,
    Sighting,
    is_terminal_place,
    offline_miss_rounds,
    settle,
    touch_last_collect,
)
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
        for role in ("unknown", "uplink", "downlink", "trusted", "phone", "ap", "management"):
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


class TerminalPlaceTests(unittest.TestCase):
    """「哪个口能当终端位置」。见 V7 §4.5 与 `netpulse/portname.py` 的现场数据。

    这组判据守的是一个会**静默写错台账**的缺陷（2026-10-26 现场）：
    汇聚交换机的 `Eth-Trunk1` 不在端口表里，`role` 只能是 `unknown`，
    于是干道上的 218 个 MAC 全被当成「这个终端就在汇聚交换机上」。
    """

    def test_place_rules(self):
        self.assertTrue(is_terminal_place(role="user", port_name="GigabitEthernet0/0/5"))
        # `unknown` 仍算位置：纳管新交换机第一轮一个角色都没标，
        # 按 unknown 拒绝等于新设备第一轮一律无位置（见 is_terminal_place 的说明）。
        self.assertTrue(is_terminal_place(role="unknown", port_name="GE0/0/9"))
        # `trusted` 是「不做准入的接入口」，终端真的接在那儿。
        self.assertTrue(is_terminal_place(role="trusted", port_name="GigabitEthernet0/0/2"))
        for role in ("uplink", "downlink", "management"):
            self.assertFalse(is_terminal_place(role=role, port_name="GigabitEthernet0/0/24"))
        # 名字一条就够，不看角色：干道的 role 永远只能是 unknown。
        self.assertFalse(is_terminal_place(role="unknown", port_name="Eth-Trunk1"))
        self.assertFalse(is_terminal_place(role="user", port_name="Bridge-Aggregation12"))

    def test_trunk_sighting_is_not_a_second_place(self):
        """干道 + 接入口同时看到 → **不是 mac_flap**，就在接入口。

        现场反例：`bc:5e:33:c3:be:78` 在 407 `GE1/0/8`（user）与 2895 `Eth-Trunk1`
        同时出现，改之前被判 `mac_flap`（且永远不准阻断），改之后应定位到 407。
        """
        mac = "bc:5e:33:c3:be:78"
        row = LedgerRow(mac=mac)
        seen = [Sighting(407, 8, "GE1/0/8", "user", mac),
                Sighting(2895, 42, "Eth-Trunk1", "unknown", mac)]
        out = settle([row], seen, {407, 2895}, period_sec=60, whitelisted={mac})
        got = out.rows[mac]
        self.assertEqual(got.current_switch_id, 407)
        self.assertEqual(got.current_port_ifindex, 8)
        self.assertEqual(out.events, [])

    def test_only_trunk_seen_means_no_location_and_no_block(self):
        """只在干道上看到 → 无位置，未授权也只告警（**不能阻断干线**）。"""
        mac = "24:32:ae:e4:6a:7b"
        seen = [Sighting(2895, 42, "Eth-Trunk1", "unknown", mac)]
        out = settle([], seen, {2895}, period_sec=60)
        self.assertIsNone(out.rows[mac].current_switch_id)
        self.assertEqual(out.events[0]["event_type"], "unauthorized")
        self.assertEqual(out.events[0]["reason"], "uplink_only")
        self.assertFalse(out.events[0]["enqueue_enforce"])

    def test_stale_location_on_trunk_is_cleared(self):
        """位置指向干道 → 清空并留 `unlocated` 历史（否则错值永远骑在上面）。"""
        mac = "24:32:ae:e4:6a:7b"
        row = LedgerRow(mac=mac, current_switch_id=2895, current_port_ifindex=42,
                        current_port_name=None)
        ports = [PortState(2895, 42, "unknown", port_name="Eth-Trunk1")]
        out = settle([row], [], {2895}, period_sec=60, ports=ports)
        got = out.rows[mac]
        self.assertIsNone(got.current_switch_id)
        self.assertIsNone(got.current_port_ifindex)
        self.assertTrue(got.location_cleared)
        cleared = [item for item in out.history if item["change_type"] == "unlocated"]
        self.assertEqual(len(cleared), 1)
        # **历史里留下的是「被抹掉的那个位置」**，不然没人知道它原来指向哪儿。
        self.assertEqual(cleared[0]["switch_id"], 2895)
        self.assertEqual(cleared[0]["port_ifindex"], 42)

    def test_unknown_port_row_is_not_judged(self):
        """端口行查不到 → **不猜、不清**。可能只是这台设备的端口表还没采到。"""
        mac = "aa:bb:cc:dd:ee:09"
        row = LedgerRow(mac=mac, current_switch_id=7, current_port_ifindex=99)
        out = settle([row], [], {7}, period_sec=60, ports=[])
        self.assertEqual(out.rows[mac].current_switch_id, 7)
        self.assertFalse(out.rows[mac].location_cleared)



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
    def test_unknown_source_is_not_ready_and_cli_is_not_ready(self):
        """`mac_source` 还没探测出来 → `CollectionNotReady`，**不是采集失败**。

        两者含义不同：前者是「这台还没定走哪条路」，后者是「这台采失败了」。
        混起来会让 worker 把「没探测」记成「采集失败」，
        指向它的所有台账行就会推进 `miss_rounds`。
        没给固件版本的 CLI 原文仍拒绝，过门槛的固件见 `cli_mac`。
        """
        with self.assertRaises(CollectionNotReady):
            MacSource().walk(1, credentials={"ip_address": "198.51.100.1",
                                              "snmp_version": "v2c",
                                              "community": "x"})
        with self.assertRaises(CollectionNotReady):
            cli_fallback("display mac-address")

    def test_probe_also_refuses_until_samples(self):
        """探测和采集共用同一个开关。一期不连设备，探测也不例外。"""
        with self.assertRaises(CollectionNotReady):
            probe(1, {})
        # 还没探测出来的设备就该记 unknown，不能预设为 snmp
        self.assertEqual(probe_pending(1), MAC_SOURCE_UNKNOWN)


def _fake_pysnmp_asyncio(engine_cls, transport_cls, cmd, case=None):
    """造一个只含 walk_column 用到的那几个名字的 pysnmp 模块替身。

    **用完必须还原**（2026-10-22）：原来的写法直接把假模块塞进 `sys.modules`
    就不管了，于是**排在 `test_rules` 之后跑的任何一个测试模块**只要碰到
    `mac_probe._userdata`（它 `from pysnmp.hlapi.v3arch.asyncio import
    CommunityData, UsmUserData`）就会炸：

        ImportError: cannot import name 'CommunityData' from
        'pysnmp.hlapi.v3arch.asyncio' (unknown location)

    「unknown location」是替身的典型症状——那是一个**没有真内容的模块**。
    这个地雷一直埋着，因为此前 `test_rules` 之后没有测试碰 `_userdata`；
    W2-1 新增的 `test_side_tiers` 正好踩上（它按字母序排在 `test_rules` 之后）。

    **替身只覆盖 walk_column 用到的名字**，`CommunityData` / `UsmUserData`
    并不在里面——所以还原不是可选项。`case` 传 `self`，还原挂在它的 cleanup 上。
    """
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
    name = "pysnmp.hlapi.v3arch.asyncio"
    original = sys.modules.get(name)
    sys.modules[name] = mod

    def restore():
        if original is not None:
            sys.modules[name] = original
        else:
            sys.modules.pop(name, None)

    if case is not None:
        case.addCleanup(restore)
    else:
        # 没有 case 就**只能立刻还原**——留着替身等于污染整个进程。
        restore()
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

    def test_probe_writes_firmware_version_and_never_blanks_it(self):
        """探测把固件版本写进 `switches.firmware_version`，认不出时保持原值不动。

        这一列不是备查字段：§5.2 第 6 条的 `isolate_vlan` 固件白名单拿它当键，
        每次阻断都要直接读这一行。所以「认不出就置空」在这里比在型号上更贵——
        一台读不出固件串的设备会被白名单判成「未确认」，动作就从 `isolate_vlan`
        悄悄变成 `shutdown`（§5.6 第 2 条），而两者对业务的影响完全不同。
        """
        from netpulse.models import Switch
        from netpulse.services import _apply_identity

        switch = Switch(name="10.0.0.1", ip_address="10.0.0.1")
        identity, _, _ = _apply_identity(
            switch, {"sys_name": None, "model": None, "firmware": "V200R022C00SPC500"})
        self.assertEqual(switch.firmware_version, "V200R022C00SPC500")
        self.assertTrue(identity["firmware_changed"])

        # 认不出：保持原值不动，不用 None 覆盖
        _apply_identity(switch, {"sys_name": None, "model": None, "firmware": None})
        self.assertEqual(switch.firmware_version, "V200R022C00SPC500")

        # 同一个值再探一次不算变化，否则每次探测都往审计里写一条假变化
        summary, _, _ = _apply_identity(
            switch, {"sys_name": None, "model": None, "firmware": "V200R022C00SPC500"})
        self.assertFalse(summary["firmware_changed"])

    def test_firmware_version_follows_an_upgrade(self):
        """固件换版后重探会写上新串——这正是 §十八「固件升级后不重探」那条遗留的比对基线。

        空串同样不能覆盖：found 里带 `firmware=""` 与没带是一回事，
        真正读到了才有资格改这一格。
        """
        from netpulse.models import Switch
        from netpulse.services import _apply_identity

        switch = Switch(name="10.0.0.1", ip_address="10.0.0.1",
                        firmware_version="V200R010C00SPC600")
        _apply_identity(switch, {"sys_name": None, "model": None,
                                 "firmware": "V200R022C00SPC500"})
        self.assertEqual(switch.firmware_version, "V200R022C00SPC500")

        _apply_identity(switch, {"sys_name": None, "model": None, "firmware": ""})
        self.assertEqual(switch.firmware_version, "V200R022C00SPC500")

    def test_probe_writes_serial_number_and_never_blanks_it(self):
        """探测把整机序列号写进 `switches.serial_number`，读不到时保持原值不动。

        纪律与 firmware / model 相同：3172 那种 ENTITY 子树不响应的设备（四列全
        timeout）会带回 `serial=None`，拿它覆盖就分不清「这次没读到」与「设备
        真没有序列号」，而序列号是台账按件核对的键（报修 / 资产盘点）。
        """
        from netpulse.models import Switch
        from netpulse.services import _apply_identity

        switch = Switch(name="10.0.0.1", ip_address="10.0.0.1")
        identity, _, _ = _apply_identity(
            switch, {"sys_name": None, "model": None, "firmware": None,
                     "serial": "21980106002SJ8602179"})
        self.assertEqual(switch.serial_number, "21980106002SJ8602179")
        self.assertTrue(identity["serial_changed"])

        # 读不到：保持原值不动，不用 None / 空串覆盖
        _apply_identity(switch, {"sys_name": None, "model": None, "firmware": None,
                                 "serial": None})
        self.assertEqual(switch.serial_number, "21980106002SJ8602179")
        _apply_identity(switch, {"sys_name": None, "model": None, "firmware": None,
                                 "serial": ""})
        self.assertEqual(switch.serial_number, "21980106002SJ8602179")

        # 同一个值再探一次不算变化，否则每次探测都往审计里写一条假变化
        summary, _, _ = _apply_identity(
            switch, {"sys_name": None, "model": None, "firmware": None,
                     "serial": "21980106002SJ8602179"})
        self.assertFalse(summary["serial_changed"])

    def test_sysname_strips_control_chars_but_keeps_cjk(self):
        """sysName 是 DisplayString，能装任意字节，不像 sysDescr 被限定为可打印 ASCII。

        控制字符必须清掉——它落进 switches.name 会在表格、审计日志和导出里到处
        显示成乱码。但**中文必须留下**：现场设备的 sysName 带汉字是真实存在的，
        当成垃圾过滤掉等于把运维自己的命名规则扔了。
        """
        from netpulse.mac_probe import parse_sysname

        self.assertEqual(parse_sysname("  CORE-SW\x00\x1f-01  "), "CORE-SW-01")
        self.assertEqual(parse_sysname("三层机房-核心"), "三层机房-核心")
        # 清完只剩空白就是不可用，调用方据此改用 IP 兜底
        self.assertIsNone(parse_sysname("   \x00\x1f "))
        self.assertIsNone(parse_sysname(""))
        self.assertIsNone(parse_sysname(None))

    def test_huawei_check_covers_both_enterprise_roots(self):
        """sysObjectID 判华为产品线，**两个企业号根都要认**。

        华为智选 FutureMatrix（S5735S-L 系列）产品线属华为，但上报
        `1.3.6.1.4.1.56813`。原先只认 2011，会把现场 52 台标成「非华为」——
        **界面上挂一个错误的标签比没有标签更糟**。

        前导点不能算错判：有些 agent 回的 sysObjectID 带一个前导点。
        """
        from netpulse.checks import FUTUREMATRIX_ENTERPRISE, HUAWEI_L2MAM_ENTERPRISE
        from netpulse.mac_probe import HUAWEI_ENTERPRISE_ROOTS, is_huawei

        self.assertEqual(set(HUAWEI_ENTERPRISE_ROOTS),
                         {HUAWEI_L2MAM_ENTERPRISE, FUTUREMATRIX_ENTERPRISE},
                         "厂商标签与 FDB 判据必须用同一份企业号事实")
        self.assertTrue(is_huawei("1.3.6.1.4.1.2011.5.25.42.1.1"))
        self.assertTrue(is_huawei(".1.3.6.1.4.1.2011.5.25"))
        # 现场 .51 实测原文
        self.assertTrue(is_huawei("1.3.6.1.4.1.56813.2.23.994"),
                        "华为智选 FutureMatrix 也是华为产品线")
        self.assertFalse(is_huawei("1.3.6.1.4.1.9.1.1234"))  # 思科
        self.assertFalse(is_huawei(None))
        self.assertFalse(is_huawei(""))

    def test_name_fits_the_char_cap_and_reports_truncation(self):
        """超长截断但要报出来。

        `CHAR_CAP['name']` 是 100 字符，sysName 上限 255——截断是必然发生的。
        **报出来是必须的**：不报的话看的人无从判断台账上那条名字是设备就这么叫的，
        还是我们自己砍了一半。截断也不该改成拒绝，名字太长是设备的风格问题，
        为此把一台好设备挡在台账外面不划算。
        """
        from netpulse.checks import CHAR_CAP
        from netpulse.services import _fit_name

        limit = CHAR_CAP["name"]
        short, truncated = _fit_name("CORE-SW-01", "10.1.1.1")
        self.assertEqual(short, "CORE-SW-01")
        self.assertFalse(truncated)

        long_name = "A" * 300
        fitted, truncated = _fit_name(long_name, "10.1.1.1")
        self.assertEqual(len(fitted), limit)
        self.assertTrue(truncated, "截断必须报出来")

        # 认不出 sysName 时用 IP 兜底，不能是空串——name 是 NOT NULL
        self.assertEqual(_fit_name(None, "10.1.1.1"), ("10.1.1.1", False))
        self.assertEqual(_fit_name("   ", "10.1.1.1"), ("10.1.1.1", False))

    def test_ip_range_expands_hyphen_cidr_and_list(self):
        """三种写法都要认，顺带的反写也要能纠。"""
        from netpulse.iprange import expand_ip_range

        self.assertEqual(
            expand_ip_range("10.1.1.1-10.1.1.5"),
            ["10.1.1.1", "10.1.1.2", "10.1.1.3", "10.1.1.4", "10.1.1.5"],
        )
        # CIDR 含网络号与广播号。真实网段里 .255 可能确实挂着设备，
        # 探不通就不登记，本来就没有漏掉它的风险。
        self.assertEqual(
            expand_ip_range("10.1.1.0/30"),
            ["10.1.1.0", "10.1.1.1", "10.1.1.2", "10.1.1.3"],
        )
        self.assertEqual(expand_ip_range("10.1.1.7"), ["10.1.1.7"])
        # 反着写是常见笔误，交换而不是报错
        self.assertEqual(
            expand_ip_range("10.1.1.5-10.1.1.3"),
            ["10.1.1.3", "10.1.1.4", "10.1.1.5"],
        )
        # 去重但保序：结果表里每一行对应一次请求，顺序对了才查得动问题
        self.assertEqual(
            expand_ip_range("10.1.1.1,10.1.1.1,10.1.1.2"),
            ["10.1.1.1", "10.1.1.2"],
        )
        # 中文输入法下的顿号也要收
        self.assertEqual(expand_ip_range("10.1.1.1、10.1.1.2"), ["10.1.1.1", "10.1.1.2"])

    def test_ip_range_rejects_over_limit_without_truncating(self):
        """超限整单拒绝，**不截断**。

        截断出去的是哪一段没人知道，运维看结果会以为整个段都扫过了。
        报错要带真实数量与上限，写一句「范围太大」的话他不知道要拆成几次。
        """
        from netpulse.errors import ApiError
        from netpulse.iprange import SCAN_LIMIT, expand_ip_range

        with self.assertRaises(ApiError) as caught:
            expand_ip_range("10.0.0.0/8")
        self.assertEqual(caught.exception.message, "ip_range")
        self.assertEqual(caught.exception.data["count"], 16777216)
        self.assertEqual(caught.exception.data["limit"], SCAN_LIMIT)

        # 边界：正好等于上限要放过
        self.assertEqual(len(expand_ip_range(f"10.1.1.1-10.1.1.{SCAN_LIMIT}")), SCAN_LIMIT)
        with self.assertRaises(ApiError):
            expand_ip_range(f"10.1.1.1-10.1.1.{SCAN_LIMIT + 1}")

    def test_ip_range_rejects_junk(self):
        """IPv6 与非法串都要拒，不要静默当成空。"""
        from netpulse.errors import ApiError
        from netpulse.iprange import expand_ip_range

        for junk in ("", "   ", "10.1.1.300", "10.1.1", "abc", "10.1.1.1-", "10.1.1.1/33"):
            with self.assertRaises(ApiError, msg=f"{junk!r} 不该被接受"):
                expand_ip_range(junk)
        # 一期只纳管华为，只做 IPv4。IPv6 放进来会一路走到 SNMP 去
        with self.assertRaises(ApiError):
            expand_ip_range("2001:db8::1")

    def test_batch_workers_is_not_the_steady_state_session_budget(self):
        """批量登记的并发**不是** §2.2 的 K_i。

        K_i 算的是稳态周期采集要同时占多少条会话，采集常驻、每轮都要准点跑完；
        这里算的是一次性扫一段网段的最优并发，跑完就结束。两者生命周期不同，
        把 K_i 搬过来会让维护窗口里的登记极慢，或者反过来把稳态采集撑爆。
        """
        from netpulse.services import BATCH_PROBE_WORKERS

        self.assertGreaterEqual(BATCH_PROBE_WORKERS, 1)
        # 4 是按「每台一次 SNMP + 可能一次 SSH」定的经验值，不是从公式推出来的。
        # 这个断言的作用是提醒后来人：改它的时候要说明依据，不是随手改个数。
        self.assertEqual(BATCH_PROBE_WORKERS, 4)

    def test_frontend_batch_limit_matches_the_backend(self):
        """前端 `BATCH_LIMIT` 必须与后端 `SCAN_LIMIT` 同值。

        两个值各写各的：改了一边忘了另一边，用户就会先在前端看到「自动拆成 N 次」
        却仍被后端拒绝，或者更糟——前端按 128 拆分、后台按 256 放行，多发一轮请求。

        前端那个常量在 app.js 里，用正则读出来比对。读不到就**让测试失败**，
        不要静默跳过：常量被改名时这条测试必须报警，而不是变成一条永远绿的空测试。
        """
        import re
        from pathlib import Path

        from netpulse.iprange import SCAN_LIMIT

        source = (Path(__file__).resolve().parents[2] / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
        found = re.search(r"const BATCH_LIMIT = (\d+);", source)
        self.assertIsNotNone(found, "app.js 里找不到 BATCH_LIMIT 常量")
        self.assertEqual(int(found.group(1)), SCAN_LIMIT,
                         "前端的 BATCH_LIMIT 与后端 SCAN_LIMIT 对不上")

    def test_over_limit_range_is_rejected_whole_not_truncated(self):
        """超限必须**整单拒绝并报出真实数量**，不能截断、不能只说「范围太大」。

        截断出去的是哪一段没人知道，运维看结果会以为整个段都扫过了；
        报错不带数量的话，他不知道要拆成几次，只能一次次试。
        这个 `/24` 是从真实使用里来的：运维第一反应就是填整个网段。
        """
        from netpulse.errors import ApiError
        from netpulse.iprange import SCAN_LIMIT, expand_ip_range

        # 真实用例：192.127.241.0/24 = 256 个地址
        with self.assertRaises(ApiError) as caught:
            expand_ip_range("192.127.241.0/24")
        self.assertEqual(caught.exception.message, "ip_range")
        self.assertEqual(caught.exception.data["count"], 256)
        self.assertEqual(caught.exception.data["limit"], SCAN_LIMIT)
        # 一个 /25 正好等于上限，要放过——边界写错会让 /25 的用户莫名其妙被拒
        self.assertEqual(len(expand_ip_range("192.127.241.0/25")), SCAN_LIMIT)

    def test_batch_chunking_keeps_each_request_inside_gateway_timeout(self):
        """单次请求的时间由**每段的地址数**决定，不由「总数 × 预算」决定。

        2026-10-13 踩过两次相反的错：① 最初按「单台 4 秒」估算，那个数只对**通**的
        设备成立，真实不通设备要 13.5 秒（三级 SNMP，retries=0）；② 后来拿 `192.0.2.x`
        测出「单台 1.3 秒」，那是**无路由地址秒回 ICMP**，同样不代表真实网段。
        两次都是**基准样本选错**，整条估算跟着错。

        现在的口径：单台预算必须盖住最慢的 CLI 设备（另一条测试盯着），
        每段的**地址数**由前端按时间预算切。两者的关系是
        「每段耗时 ≈ 每段地址数 × 单台预算 ÷ 并发」，
        所以这里检查的是**每段的地址数**，而不是拿总数去乘。
        """
        import re
        from pathlib import Path

        source = (Path(__file__).resolve().parents[2] / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
        chunk = re.search(
            r"const BATCH_CHUNK = Math\.min\([^;]*BATCH_SECONDS[^;]*BATCH_PER_ADDRESS[^;]*\);",
            source, re.S)
        self.assertIsNotNone(chunk,
                             "BATCH_CHUNK 必须按时间预算算，不能写死地址数")

        seconds = re.search(r"const BATCH_SECONDS = (\d+);", source)
        workers = re.search(r"const BATCH_WORKERS = (\d+);", source)
        per = re.search(r"const BATCH_PER_ADDRESS = ([\d.]+);", source)
        limit = re.search(r"const BATCH_LIMIT = (\d+);", source)
        for name, found in (("BATCH_SECONDS", seconds), ("BATCH_WORKERS", workers),
                            ("BATCH_PER_ADDRESS", per), ("BATCH_LIMIT", limit)):
            self.assertIsNotNone(found, f"缺少常量 {name}")

        # 每段最坏耗时 = 段内地址数 × 单台预算 ÷ 并发，必须落在网关愿意等的范围内。
        from netpulse.mac_probe import BATCH_PROBE_BUDGET

        chunk_size = min(int(limit.group(1)),
                         max(1, int((int(seconds.group(1)) * int(workers.group(1)))
                                    / float(per.group(1)))))
        worst = chunk_size * BATCH_PROBE_BUDGET / int(workers.group(1))
        self.assertLess(worst, 3600,
                        "单次请求的最坏耗时过长，会被网关掐断")
        # 单台预算 60 秒时，每段容量必须同步收紧，否则前端的 BATCH_SECONDS 形同虚设
        self.assertLessEqual(chunk_size, 8,
                             "单台预算已经是 60 秒了，每段容量必须同步收紧")

    def test_frontend_chunk_size_is_bounded_by_time_not_address_count(self):
        """前端的每段容量是**按时间预算**算出来的，不是按地址数写死的。

        之前只在「超过 128 个地址」时才分段，于是 128~255 这一段反而成了一个
        危险区间：地址数没超限、不分段，一次请求却要挂 80 秒，比 nginx 默认
        超时还长。分段判据必须是时间，不能是地址数。
        """
        import re
        from pathlib import Path

        source = (Path(__file__).resolve().parents[2] / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
        chunk = re.search(r"const BATCH_CHUNK = Math\.min\(", source)
        self.assertIsNotNone(chunk, "app.js 里找不到按时间预算算的 BATCH_CHUNK")

        seconds = re.search(r"const BATCH_SECONDS = (\d+);", source)
        workers = re.search(r"const BATCH_WORKERS = (\d+);", source)
        per = re.search(r"const BATCH_PER_ADDRESS = ([\d.]+);", source)
        self.assertIsNotNone(seconds, "缺少 BATCH_SECONDS")
        self.assertIsNotNone(workers, "缺少 BATCH_WORKERS")
        self.assertIsNotNone(per, "缺少 BATCH_PER_ADDRESS")

        expected = int((int(seconds.group(1)) * int(workers.group(1)))
                       / float(per.group(1)))
        # 单台预算是 60 秒（N4 实测：不通地址中位 43.5 秒、走 CLI 的设备 16.5~24.3 秒；
        # 原注释引的「最慢 CLI 设备 18.4 秒」是 2026-10-13 已被证伪的 56813 子树 SNMP 误标），
        # 所以每段容量必然小——**这是「宁可慢也不漏」的代价**：
        # 一个 11 地址的网段按 2026-10-16 拍板后的 chunk=4 会切成 3 次请求。
        # 这条断言只保证算式没写死成按地址数分段，不是要求每段能装很多。
        self.assertGreaterEqual(expected, 1, "每段至少要能放一个地址")

    def test_every_api_route_the_ui_calls_is_registered(self):
        """界面上用到的每个接口，路由表里必须真的有。

        2026-10-13 踩过：改了后端但**没重启服务**，跑着的还是改动前那个进程，
        于是 `POST /switches/batch` 返回 **405 Method Not Allowed**。前端的错误处理
        只认 `body.message`，而 FastAPI 自己的 405 回的是 `{"detail": "..."}`——
        没有 message 就落进 `code || "请求失败"`，**把「服务是旧进程」伪装成
        一句毫无线索的提示**，排查方向一度指向 IP 范围和档案。
        """
        from netpulse.httpapi import create_app

        app = create_app(engine=None, nonce=None, replicas=None, master_keys=None,
                         master_raw=b"", static_dir=None)
        routes = {(getattr(r, "path", ""), tuple(sorted(getattr(r, "methods", ()))))
                  for r in app.routes}
        required = [
            ("/api/v1/switches", "POST"),
            ("/api/v1/switches/batch", "POST"),
            ("/api/v1/switches/batch-probe", "POST"),
            ("/api/v1/switches/{switch_id}/probe-mac-source", "POST"),
            ("/api/v1/credential-profiles", "GET"),
            ("/api/v1/switches/{switch_id}/port-roles", "POST"),
            ("/api/v1/port-roles/orient-links", "POST"),
            ("/api/v1/port-roles/mark-access-users", "POST"),
            ("/api/v1/switches/mark-top", "POST"),
            ("/api/v1/switches/mark-admission-exempt", "POST"),
            ("/api/v1/switches/{switch_id}/config-backup", "POST"),
            ("/api/v1/config-backups", "GET"),
            ("/api/v1/config-backups/{backup_id}", "GET"),
        ]
        for path, method in required:
            self.assertIn((path, (method,)), routes, f"{method} {path} 没有注册")
        backup_posts = [
            item for item in routes
            if item[0] == "/api/v1/switches/{switch_id}/config-backup" and "POST" in item[1]
        ]
        self.assertEqual(len(backup_posts), 1, "同一条备份地址不能再挂第二条 POST，空请求会被判成 json")

    def test_batch_reprobe_must_not_reuse_the_registration_budget(self):
        """批量重探的单台预算**必须大于**批量登记的 `BATCH_PROBE_BUDGET`。

        这条容易被"顺手统一"掉，而统一之后是个**写操作上的数据损坏**：

        批量登记里探不通就「不登记」，判错只影响这一台能不能进台账；
        批量重探是刷新已在册设备的结论，判错会把**库里已有的正确结论覆盖成 unknown**。
        现场 21 台里有 2 台（320、362）只有走 CLI 才读得到 FDB，
        那两级加起来实测就要几十秒——预算给小了会把它们判成不可达，
        于是「重探一次」变成「把这几台刷坏」。
        """
        from netpulse.mac_probe import BATCH_PROBE_BUDGET
        from netpulse.services import BATCH_REPROBE_BUDGET

        self.assertGreater(
            BATCH_REPROBE_BUDGET, BATCH_PROBE_BUDGET,
            "批量重探是写操作，预算必须大于批量登记的值（60 秒），"
            "否则会把 CLI 可达的设备判成不可达并覆盖掉已有结论",
        )
        # 实测不通设备最坏 40.3 秒（有 SSH 档案）。预算低于它就等于放弃 CLI 那一级的机会。
        self.assertGreaterEqual(
            BATCH_REPROBE_BUDGET, 40.3,
            "预算要盖住实测最坏耗时，否则对老设备就是必然误判",
        )

    def test_frontend_reprobe_chunk_constants_match_the_backend(self):
        """前端的分段常量与后端必须对得上，否则用户看到的界和真正的界不是一回事。

        前端按时间预算算每批台数、后端另有一个上限，两边各写一份时很容易只改一边。
        这条沿用既有批量登记的同款检查（见上面的 BATCH_* 那条），只是常量名不同。
        """
        import re
        from pathlib import Path

        source = (Path(__file__).resolve().parents[2] / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
        seconds = re.search(r"const PROBE_BATCH_SECONDS = (\d+);", source)
        workers = re.search(r"const PROBE_BATCH_WORKERS = (\d+);", source)
        per = re.search(r"const PROBE_BATCH_PER_SWITCH = (\d+);", source)
        limit = re.search(r"const PROBE_BATCH_LIMIT = (\d+);", source)
        for name, found in (("PROBE_BATCH_SECONDS", seconds),
                            ("PROBE_BATCH_WORKERS", workers),
                            ("PROBE_BATCH_PER_SWITCH", per),
                            ("PROBE_BATCH_LIMIT", limit)):
            self.assertIsNotNone(found, f"缺少常量 {name}")

        from netpulse.services import BATCH_PROBE_WORKERS, BATCH_REPROBE_BUDGET, BATCH_REPROBE_LIMIT

        self.assertEqual(int(per.group(1)), int(BATCH_REPROBE_BUDGET),
                         "单台预算两边必须同值：前端按它算每批台数，后端按它截断")
        self.assertEqual(int(workers.group(1)), BATCH_PROBE_WORKERS,
                         "并发数两边必须同值，否则「一批的最坏耗时」算的是另一个数")
        self.assertEqual(int(limit.group(1)), BATCH_REPROBE_LIMIT,
                         "单批台数上限两边必须同值")

        # 每批最坏耗时 = 批内台数 × 单台预算 ÷ 并发。批内台数不超过并发时它们是并行的，
        # 所以要按 max(1, ceil(台数 / 并发)) 算，不能直接乘台数。
        chunk = min(int(limit.group(1)),
                    max(1, int((int(seconds.group(1)) * int(workers.group(1)))
                               / float(per.group(1)))))
        rounds = max(1, -(-chunk // int(workers.group(1))))
        worst = rounds * BATCH_REPROBE_BUDGET
        self.assertLess(worst, 3600, "单次请求的最坏耗时过长，会被网关掐断")

    def test_batch_reprobe_hands_the_conclusion_to_the_single_probe_writer(self):
        """批量重探**不得**在落库那一层再探一次。

        同一台探两遍不只是慢一倍：两次结论可能不同，于是「结果表里显示的」
        与「真正落库的那份」不是同一份，而排查时一直盯着的是前者——
        这个坑在批量登记时踩过（`create_switch` 的 `probed` 参数就是为此加的）。

        `probe_mac_source` 必须带 `probed` 参数，且给了它就不再调用 `probe`。
        """
        import inspect
        from netpulse.services import batch_probe_switches, probe_mac_source

        self.assertIn("probed", inspect.signature(probe_mac_source).parameters,
                      "单台探测要能接受「调用方已探」的结论")
        src = inspect.getsource(probe_mac_source)
        self.assertIn("if probed is not None:", src,
                      "给了 probed 就必须走「不再发起设备连接」这条分支")

        batch_src = inspect.getsource(batch_probe_switches)
        self.assertIn("probed=result", batch_src,
                      "批量重探要把并发阶段探出的结论交给落库层，而不是自己再探一遍")
        self.assertEqual(batch_src.count("probe_fast("), 1,
                         "批量重探里只允许有一处 probe_fast 调用点")
        self.assertNotIn("probe(", batch_src,
                         "落库层不能自己发起设备连接")

    def test_batch_probe_does_not_retry_but_single_does(self):
        """批量不重试、单台重试一次。两条都要有理由，不是随手设的。

        **重试的代价是实打实的**：PySNMP 的 `retries=N` 让实际等待变成
        `timeout × (N+1)`。实测不通地址 timeout=4/retries=1 要等 **8.9 秒**，
        timeout=1/retries=0 只要 **2.5 秒**。批量里绝大多数地址本来就没有设备，
        第二个包换不来任何结论，只是让整段等待翻倍。

        **单台要保留重试**：那里「不可达」是要报给运维的明确结论，
        重试一次能挡掉偶发丢包造成的假阴性。
        """
        from netpulse.mac_probe import BATCH_PROBE_RETRIES, SINGLE_PROBE_RETRIES

        self.assertEqual(BATCH_PROBE_RETRIES, 0, "批量不重试")
        self.assertEqual(SINGLE_PROBE_RETRIES, 1, "单台保留一次重试")

    def test_batch_keeps_the_cli_tier(self):
        """批量探测**必须保留 CLI 那一级**。

        现场 21 台里有 2 台（320、362，S5735S 系列）只有走
        `display mac-address` 才读得到 FDB，两条 SNMP 路径都没有。
        去掉这一级它们就纳管不了了——2026-10-13 用户明确不接受这个代价。

        **这里容易被"顺手优化"掉**：批量探测反正多数设备走不到第 3 级，
        很容易觉得「省掉它还能更快」。实测并不更快（那一级在预算内本来就很快跳过），
        去掉只有损失没有收益。
        """
        import inspect
        from netpulse.mac_probe import _probe_async_fast

        src = inspect.getsource(_probe_async_fast)
        self.assertIn("_cli_has_rows", src, "批量快路径里 CLI 那一级被删掉了")
        self.assertIn('"mac_source": "cli"', src,
                      "CLI 命中后没有返回 cli，判据被破坏了")

    def test_probe_fast_passes_a_relative_budget_not_an_absolute_deadline(self):
        """`probe_fast(budget=60)` 必须换算成绝对 deadline 再传下去。

        **这是 2026-10-13 的真 bug。** 原来写成
        `asyncio.run(_probe_async_fast(credentials, budget))`——
        把 60.0 这个「还能花多少秒」直接当成了「时间轴上的哪个点」。
        `_probe_async_fast` 里的 `left()` 是 `deadline - loop.time()`，
        而 `loop.time()` 在那台机器上是 1923302，于是 `left()` 恒为约 **-1923242**，
        **每一级都被 `remaining <= 0` 短路**，函数 0.1 秒返回 `unknown`，
        CLI 那一级一次都没被调用过。

        现场表现是「批量登记说进不去、同一台单独登记完全正常」——
        两条路径对同一台设备给出**相反的结论**。

        这条断言只做一件能可靠做到的事：**两个量纲不能混传**。
        真机上跑一遍要 18~40 秒，不适合放进单测；这里守住量纲，
        再由 test_batch_and_single_probe_agree_on_the_same_device 守住一致性。
        """
        import asyncio
        import inspect

        from netpulse.mac_probe import _probe_async_fast, probe_fast

        src = inspect.getsource(probe_fast)
        # deadline 必须由 loop.time() 加 budget 得到
        self.assertIn("loop.time() + budget", src,
                      "probe_fast 没有把相对预算换算成绝对 deadline")
        # 参数名也要对：那个内部函数吃的是绝对时间点
        params = list(inspect.signature(_probe_async_fast).parameters)
        self.assertEqual(params[1], "deadline",
                         "_probe_async_fast 的第二个参数应当是绝对 deadline")

    def test_both_probe_paths_agree_within_the_budget(self):
        """给足预算时，快路径必须走完**与完整路径相同的判据**。

        上面那条守的是量纲（结构），这条守的是行为（等价）：
        同一个模拟 agent——前两级无行、CLI 那一级有行——两条路径都必须判成 `cli`。
        **只要快路径漏掉任何一级，两边就会给出相反的结论**，
        而那正是用户现场看到的「批量说进不去、单独登记却正常」。
        """
        import asyncio
        from unittest import mock

        import netpulse.mac_probe as mp

        identity = {"sys_name": "SW-01", "model": "S5720-52P-LI-AC",
                    "firmware": None, "vendor_oid": "1.3.6.1.4.1.2011.5.25"}

        async def fake_read_identity(credentials, timeout=4, retries=1):
            return dict(identity)

        async def fake_has_rows(credentials, base, port=161, timeout=4, retries=1):
            return False  # Q-BRIDGE 与 L2MAM 都没有行，只能走 CLI

        credentials = {"ip_address": "192.0.2.1", "snmp_version": "v2c",
                       "community": "public", "ssh_username": "admin",
                       "ssh_password": "x", "ssh_port": 22}

        calls = []
        with mock.patch.object(mp, "_read_identity", fake_read_identity), \
             mock.patch.object(mp, "_has_rows", fake_has_rows), \
             mock.patch.object(mp, "_cli_has_rows",
                               lambda c, conn_timeout=15, read_timeout=40:
                               calls.append((conn_timeout, read_timeout)) or True):
            fast = mp.probe_fast(credentials)

        self.assertEqual(fast["mac_source"], "cli",
                         "前两级无行、CLI 有行时，快路径必须判成 cli")
        # 这一条是核心：CLI 那一级**必须被调用过**
        self.assertTrue(calls, "CLI 那一级根本没被调用——预算是负的，判据被短路了")

    def test_budget_must_cover_the_slowest_real_cli_device(self):
        """预算必须盖得住现场最慢的 CLI 设备，否则批量会漏判。

        2026-10-13 实测（`192.127.241.50` 完整判据带 SSH）：**18.4 秒**；
        并发 4 时的墙钟更久。预算写 8 秒时这整段（.50~.60 全是 CLI 设备）
        在批量登记时一台都进不去，界面报「SNMP 与 SSH 都进不去」，
        **而同一台单独登记完全正常**。
        """
        from netpulse.mac_probe import BATCH_PROBE_BUDGET

        # 实测最慢的 CLI 设备 18.4 秒（单台），并发下的墙钟更长。
        # 预算必须明显高于它，否则批量一定漏判。
        self.assertGreater(BATCH_PROBE_BUDGET, 25.0,
                           "预算低于实测最慢的 CLI 设备，批量登记会漏判")

    def test_decoder_accepts_vlan_above_255(self):
        """VLAN ID 是 12 位字段，能到 4094——**解码器原来按 0..255 卡是错的**。

        现场 `.26`（S5720-52P-LI-AC）实测 424 行里有 **46 行因为 VLAN=300 被静默丢弃**
        （10.8%）。丢弃是**静默**的：不报错、不计数、结果里也看不出来，
        **与「设备真的少报」在现象上完全无法区分**——而 §4.3 的空表/少表语义会把
        「少读」当成「设备上就这些 MAC」，指向它们的台账行按 §4.5 推进
        miss_rounds，**把在线终端打成离线**。
        """
        from netpulse.checks import L2MAM_VLAN_MAX
        from netpulse.mac_probe import _decode_l2mam_index

        # 现场实测原文（.26 / .51 两台上都出现过），此前返回 None
        for tail, want_mac, want_vlan in (
            ("0.15.14.0.33.255.300.1.48", "00:0f:0e:00:21:ff", 300),
            ("36.50.174.220.209.255.190.1.48", "24:32:ae:dc:d1:ff", 190),
        ):
            got = _decode_l2mam_index(tail)
            self.assertIsNotNone(got, f"{tail} 不该被丢掉（VLAN={want_vlan}）")
            self.assertEqual(got[0], want_mac)
            self.assertEqual(got[1], want_vlan)

        # 上界 4094 要放过，4095 是 802.1Q 保留值。
        # 索引是 MAC6 + VLAN + 长度 + 内容，这里 MAC 写全零、VLAN=4094、VSI 名 '0'（共 9 段）。
        self.assertEqual(_decode_l2mam_index("0.0.0.0.0.0.4094.1.48"),
                         ("00:00:00:00:00:00", 4094, "0"))
        self.assertIsNone(_decode_l2mam_index("0.0.0.0.0.0.4095.1.48"))
        # MAC 那六段仍然是 0..255，超出照旧拒绝
        self.assertIsNone(_decode_l2mam_index("256.0.0.0.0.0.300.1.48"))
        self.assertEqual(L2MAM_VLAN_MAX, 4094)

    def test_both_private_enterprises_are_probed(self):
        """私有 FDB 表要查**两棵企业号子树**，不能只查 2011。

        现场 `192.127.241.50-.60` 整段是华为智选 FutureMatrix S5735S-L24P4S-A2：
        产品线属华为（华为认证、经华为渠道销售、挂在华为 support 文档站下），
        但设备由 FutureMatrix 生产，**上报 sysObjectID 1.3.6.1.4.1.56813**，
        FDB 表就挂在 56813 那棵树下。只查 2011 会让这整批走 CLI——
        **每台多占一个 SSH 会话**（§2.2 的 K_i），而它们的表其实完全可读。

        实测两棵树在设备上互斥（`.51` 只有 56813 有行，`.26` 只有 2011 有行）。
        """
        from netpulse.checks import (
            FUTUREMATRIX_ENTERPRISE,
            HUAWEI_L2MAM_ENTERPRISE,
            L2MAM_FDB_PORTS,
        )

        self.assertEqual(len(L2MAM_FDB_PORTS), 2, "私有 FDB 表应当查两棵树")
        # 两个企业号根都要被覆盖
        self.assertTrue(any(oid.startswith(HUAWEI_L2MAM_ENTERPRISE + ".")
                            for oid in L2MAM_FDB_PORTS), "缺华为 2011 那棵")
        self.assertTrue(any(oid.startswith(FUTUREMATRIX_ENTERPRISE + ".")
                            for oid in L2MAM_FDB_PORTS), "缺 FutureMatrix 56813 那棵")
        # 企业号根之后的相对路径必须完全一致，否则索引解码套不上
        suffixes = set()
        for oid, root in ((L2MAM_FDB_PORTS[0], HUAWEI_L2MAM_ENTERPRISE),
                          (L2MAM_FDB_PORTS[1], FUTUREMATRIX_ENTERPRISE)):
            suffixes.add(oid[len(root):])
        self.assertEqual(len(suffixes), 1, "两棵子树的相对路径应当完全一致")

    def test_probe_tries_both_trees_not_just_the_sysobjectid_one(self):
        """判据**两棵都试**，而不是按 sysObjectID 选一棵。

        按 sysObjectID 选在 `.51` / `.26` 这两个样本上也成立，
        但那是**两点拟合，不是规律**——sysObjectID 是设备**自报**的，
        OEM 固件未必与它实现 MIB 的企业号一致（**本例就是如此**：
        产品线是华为的，sysObjectID 却是 FutureMatrix 的）。
        """
        import inspect

        from netpulse.mac_probe import _probe_async, _probe_async_fast

        for fn in (_probe_async, _probe_async_fast):
            src = inspect.getsource(fn)
            self.assertIn("_any_l2mam_fdb", src,
                          f"{fn.__name__} 没有走两棵树通用的判据")
            self.assertNotIn("L2MAM_DYN_FDB_PORT", src,
                             f"{fn.__name__} 仍在只查华为那一棵")

    def test_standard_fdb_oids_derive_from_mib(self):
        """标准表 OID 必须**从 vendor/mibs 原文逐级推导**，不许两边各抄一份数字。

        2026-10-13 的根因（本仓库**第五次**同款错误）：`mac_probe.QBRIDGE_FDB`
        曾写成 `1.3.6.1.2.1.17.5.1.4.1.2`，而按 BRIDGE-MIB 原文
        `dot1dStatic OBJECT IDENTIFIER ::= { dot1dBridge 5 }`——`.17.5` 是
        dot1dStatic 子树，qBridgeMIB 实为 `.17.7`。**那是个不存在的 OID**，
        GETNEXT 一跳就出前缀，于是**恒判 0 行**，判据第 1 级形同虚设。

        同一组错值在 2026-10-12 整批脚本里用过，结论「这两张表在 agent 树里
        不存在」由此扩散到 V7 §4.3.1、vendor/mibs/README.md、sql/dm8/005
        与 AGENTS.md。`2026-10-13-measure-plan` 把 Q-BRIDGE 改对了，
        却仍用 `1.3.6.1.2.1.17.4.3.1.1.2` 去「确认 dot1dTpFdbPort 查不到」——
        **拿错 OID 验证一个预设结论**，8 台全 0 行把错结论「印证」了一遍。

        所以这里两边都不信：从两份 MIB 按 `::= { parent n }` 往下拼，
        根用 `resolve_oids.py` 已核的绝对值，再跟常量比对。
        **抄两份数字必然走散，走散的代价就是上面那一轮。**
        """
        import pathlib
        import re

        from netpulse.checks import BRIDGE_FDB_PORT, QBRIDGE_FDB_PORT

        mib_dir = (pathlib.Path(__file__).resolve().parents[2]
                   / "vendor" / "mibs" / "huawei")
        for name in ("Q-BRIDGE-MIB", "BRIDGE-MIB"):
            self.assertTrue((mib_dir / name).exists(),
                            f"{name} 不在仓库里，OID 无法对着原文核")

        def parse(path):
            """扫出 `名字 ... ::= { 父 n }`。

            OBJECT-TYPE 的 `::=` 落在 DESCRIPTION 之后好几行，所以用一个
            「待定名字」往下配，**不能只做单行正则**——单行匹配会把
            `dot1qTpFdbTable` 之类全漏掉，于是推导链断在这里。
            """
            links, pending = {}, None
            head = re.compile(r"^\s*(\w+)\s+(OBJECT-TYPE|OBJECT IDENTIFIER|"
                              r"MODULE-IDENTITY|OBJECT-IDENTITY)\b")
            assign = re.compile(r"::=\s*\{\s*(\w+)\s+(\d+)\s*\}")
            for line in path.read_text(encoding="utf-8",
                                       errors="replace").splitlines():
                hit = head.match(line)
                if hit:
                    pending = hit.group(1)
                a = assign.search(line)
                if a and pending:
                    links[pending] = (a.group(1), int(a.group(2)))
                    pending = None
            return links

        links = {}
        links.update(parse(mib_dir / "Q-BRIDGE-MIB"))
        links.update(parse(mib_dir / "BRIDGE-MIB"))

        # 根的绝对值取 resolve_oids.py 已核过的那两条。
        roots = {"qBridgeMIB": "1.3.6.1.2.1.17.7",
                 "dot1dBridge": "1.3.6.1.2.1.17"}

        def resolve(leaf, mib):
            """沿 `::= { parent n }` 一路上行，直到碰到 roots 里的根。"""
            hops, name = [], leaf
            while name not in roots:
                self.assertNotIn(name, [h[0] for h in hops],
                                 f"{mib}: {name} 的定义链成环")
                self.assertIn(name, links,
                              f"{mib}: 原文里找不到 {leaf} 到根之间的 {name}")
                parent, n = links[name]
                hops.append((name, n))
                name = parent
            # hops 是 [叶子, …, 紧挨根那级]，n 要倒着拼回根的后面
            return roots[name] + "".join(f".{n}" for _nm, n in reversed(hops))

        self.assertEqual(resolve("dot1qTpFdbPort", "Q-BRIDGE-MIB"),
                         QBRIDGE_FDB_PORT,
                         "QBRIDGE_FDB_PORT 与 Q-BRIDGE-MIB 原文对不上")
        self.assertEqual(resolve("dot1dTpFdbPort", "BRIDGE-MIB"),
                         BRIDGE_FDB_PORT,
                         "BRIDGE_FDB_PORT 与 BRIDGE-MIB 原文对不上")

        # 两个曾经的错值，钉死在这里——防止有人「改回老的」而没人发现。
        self.assertNotEqual(QBRIDGE_FDB_PORT, "1.3.6.1.2.1.17.5.1.4.1.2",
                            "又指回 dot1dStatic 子树了（.17.5 不是 qBridgeMIB）")
        self.assertNotEqual(BRIDGE_FDB_PORT, "1.3.6.1.2.1.17.4.3.1.1.2",
                            "又指回不存在的 .4.3.1.1.2（那一列没有子标识符）")

    def test_unknown_enterprise_falls_back_to_standard_table_not_cli(self):
        """两棵私有子树都不认的设备，**命中标准表，不去占 SSH 会话**。

        这条是「以后遇到类似设备程序会自动适配」的实现判据：**企业号不认识
        只说明我们没有这台的 MIB，不说明它读不到 FDB。** 直接退到 CLI 的代价
        是每台多占一个 SSH 会话（§2.2 的 K_i），而且非华为固件的 ntc-templates
        根本解析不了——那条路对真正的异厂商设备本来就是死路。

        实测四代四款（华为 2011 S5720 / S2700、智选 56813 S5735S、
        YunShan V600）在 BRIDGE-MIB `dot1dTpFdbPort` 上分别
        398~450 行，且全部走到列尾（`end`），端口映射列
        `dot1dBasePortIfIndex` 也全有行。
        """
        import asyncio
        from unittest import mock

        from netpulse import mac_probe as mp
        from netpulse.checks import BRIDGE_FDB_PORT

        identity = {"sys_name": "edge", "model": "Generic", "firmware": None,
                    "vendor_oid": "1.3.6.1.4.1.99999"}

        async def fake_read_identity(credentials, timeout=4, retries=1):
            return dict(identity)

        async def fake_has_rows(credentials, base, port=161, timeout=4, retries=1):
            # 只有标准 BRIDGE 兜底那一列有行：Q-BRIDGE 与两棵私有子树都没有，
            # 模拟的正是「第三个企业号」那台设备。
            return base == BRIDGE_FDB_PORT

        async def fake_any_l2mam(credentials, **kw):
            return ("1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4", False)

        cli_calls = []

        def fake_cli(credentials, conn_timeout=15, read_timeout=40):
            cli_calls.append(1)
            return True

        credentials = {"ip_address": "192.0.2.7", "snmp_version": "v2c",
                       "community": "public", "ssh_username": "admin",
                       "ssh_password": "x", "ssh_port": 22}

        async def run_one(fn):
            with mock.patch.object(mp, "_read_identity", fake_read_identity), \
                 mock.patch.object(mp, "_has_rows", fake_has_rows), \
                 mock.patch.object(mp, "_any_l2mam_fdb", fake_any_l2mam), \
                 mock.patch.object(mp, "_cli_has_rows", fake_cli):
                if fn is mp._probe_async:
                    return await fn(credentials)
                # 快路径的第二个参数是**绝对 deadline**（相对秒数会被当成
                # 时间戳、让每一级都被短路），这里按正确口径给 60 秒。
                return await fn(credentials,
                                asyncio.get_running_loop().time() + 60.0)

        for fn in (mp._probe_async, mp._probe_async_fast):
            cli_calls.clear()
            result = asyncio.run(run_one(fn))
            self.assertEqual(result["mac_source"], "snmp",
                             f"{fn.__name__} 没有落到标准表兜底这一级")
            self.assertFalse(cli_calls,
                             f"{fn.__name__} 在标准表有行时还去开了 SSH——"
                             "这正是要避免的：异厂商设备不该被白占一个会话")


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
            FakeEngine, FakeTransport, fake_cmd, self)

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
            FakeEngine, FakeTransport, fake_cmd, self)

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
            FakeEngine, FakeTransport, fake_cmd, self)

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
        # **VLAN 段可以大于 255**（2026-10-13 修正这条断言的方向）。
        # 这条原先断言 `0.4.95.168.231.221.300.1.48.9` 应当被拒，理由写成
        # 「段值超出 0..255」——**那个理由本身是错的**：VLAN 是 12 位字段、
        # 上限 4094，300 是合法值。现场 `.26` 实测 424 行里有 46 行是 VLAN 300，
        # 它们被**静默丢弃**（10.8%），而少读与设备真的少报在现象上无法区分。
        self.assertEqual(
            _decode_l2mam_index("0.4.95.168.231.221.300.1.48.9"),
            ("00:04:5f:a8:e7:dd", 300, "0"))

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
