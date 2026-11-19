"""设备能力自检验（2026-11-08，§26）。

判据全部离线、纯文本；钉死的重点是**四态语义的边界**（2026-11-08 用户拍板）：
残缺 = 有部分命令但使能不完整（纯配置维度）；可下发 = 叠加角标（动作维度）；
trap 具备 = target-host 指向 NetPulse + notify-view 覆盖 + IFNET on。
"""
import unittest
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
from asgi_support import call  # noqa: E402

from netpulse import app_settings
from netpulse import switch_capability as sc

# §30.14：判据现在读「网页设置 > env」。本模块测的是**配置文本的判据**，
# 地址来源一律用 `patch.dict(os.environ, ...)` 给定，所以整个模块期间把设置
# 文件指向一个不存在的临时路径——否则线上真写了 192.127.32.11 之后，
# 「未配置 → 降级（指向未核）」那条用例会被真实文件带偏而假红。
_TMP = tempfile.TemporaryDirectory()
_SETTINGS_PATCH = None


def setUpModule():
    global _SETTINGS_PATCH
    _SETTINGS_PATCH = mock.patch.object(
        app_settings, "SETTINGS_PATH", Path(_TMP.name) / "app_settings.json")
    _SETTINGS_PATCH.start()


def tearDownModule():
    if _SETTINGS_PATCH is not None:
        _SETTINGS_PATCH.stop()
    _TMP.cleanup()

_NOW = datetime(2026, 11, 8, 4, 0, 0)
_FRESH = _NOW - timedelta(hours=6)


def _cfg(*lines: str) -> str:
    return "\n".join(lines)


_26_CONFIG = _cfg(
    "snmp-agent sys-info version v3",
    "snmp-agent usm-user v3 u1 group nms01 authentication-mode sha2a-256 %^%dummy%^% privacy aes256 %^%dummy%^%",
    "snmp-agent group v3 nms01 privacy read-view HWview",
    "snmp-agent trap disable",
    "snmp-agent target-host trap address udp-domain 10.9.9.9 params securityname u1 v3 privacy",
    "clock timezone Beijing,Chongqing,Hongkon,Urumqi add 08:00:00",
    "ntp-service unicast-server 192.127.8.2",
    "info-center loghost 192.127.6.3",
)

_R010 = "V200R010C00SPC600"
_R024 = "V200R024C00SPC500"
_R023 = "V200R023C00SPC100"   # 不在任何 pack 白名单里


class TrapCapabilityTests(unittest.TestCase):
    def _env(self, address="192.127.32.11"):
        return patch.dict("os.environ", {"TRAP_RECEIVE_ADDRESS": address})

    def test_full_pieces_pointing_to_us_is_ok(self):
        config = _26_CONFIG.replace("snmp-agent trap disable", "snmp-agent trap enable") \
            .replace("10.9.9.9", "192.127.32.11") \
            .replace("privacy read-view HWview", "privacy read-view HWview notify-view HWview") \
            + "\nsnmp-agent mib-view included HWview 1.3.6.1" \
            + "\nsnmp-agent trap enable feature-name IFNET"
        with self._env():
            cap = sc.trap_capability(config, firmware=_R010)
        self.assertEqual(cap.state, sc.OK)
        self.assertFalse(cap.pushable)          # 具备的台不需要推
        self.assertTrue(cap.detail["receive_address_configured"])

    def test_partial_missing_notify_view_with_pushable_firmware(self):
        # .26 真实基线形态：有 usm/group/target-host，缺 notify-view + IFNET off。
        with self._env():
            cap = sc.trap_capability(_26_CONFIG, firmware=_R010)
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertTrue(cap.pushable)
        self.assertIn("notify-view", "、".join(cap.detail["missing"]))

    def test_partial_missing_notify_view_without_pushable_firmware(self):
        with self._env():
            cap = sc.trap_capability(_26_CONFIG, firmware=_R023)
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertFalse(cap.pushable)          # 残缺是配置维度，白名单只管角标

    def test_target_host_pointing_elsewhere_is_partial(self):
        config = _26_CONFIG.replace("snmp-agent trap disable", "snmp-agent trap enable") \
            + "\nsnmp-agent trap enable feature-name IFNET"
        with self._env(address="192.127.32.11"):
            cap = sc.trap_capability(config, firmware=_R024)
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertTrue(any("未指向 NetPulse" in m for m in cap.detail["missing"]))

    def test_receive_address_unset_degrades_with_honest_detail(self):
        with patch.dict("os.environ", {}, clear=True):
            cap = sc.trap_capability(_26_CONFIG, firmware=_R010)
        self.assertFalse(cap.detail["receive_address_configured"])
        # 未配置时降级为「配了即具备（指向未核）」，但不允许谎称指向已核。
        self.assertFalse(cap.detail["receive_address"] and
                         cap.state == sc.OK and
                         "未核" not in str(cap.detail))

    def test_no_snmp_at_all_is_none(self):
        with self._env():
            cap = sc.trap_capability("sysname foo\n#", firmware=_R010)
        self.assertEqual(cap.state, sc.NONE)
        self.assertTrue(cap.pushable)           # 无·可下发：三件全缺但固件可推

    def test_pushable_has_no_union_whitelist_shortcut(self):
        # 「固件在任一白名单里」的并集口径已在 §30.7 被否证（R024 缺 notify-view
        # 时一件都补不了却显示可下发），常量随之下线——留着只会被人再用一次。
        self.assertFalse(hasattr(sc, "_TRAP_PUSHABLE_FW"))


class NonTrapCapabilityTests(unittest.TestCase):
    def test_syslog_ok_counts_ips_and_ignores_source_lines(self):
        cap = sc.syslog_capability(_26_CONFIG)
        self.assertEqual(cap.state, sc.OK)
        self.assertEqual(cap.detail["loghost_ips"], ["192.127.6.3"])

    def test_syslog_partial_when_only_source_line(self):
        cap = sc.syslog_capability("info-center loghost source Vlanif241")
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertTrue(cap.detail["source_line_only"])

    def test_syslog_none(self):
        self.assertEqual(sc.syslog_capability("sysname foo").state, sc.NONE)

    def test_timezone_ok_at_plus_eight(self):
        self.assertEqual(sc.timezone_capability(_26_CONFIG).state, sc.OK)

    def test_timezone_partial_at_other_offset(self):
        cap = sc.timezone_capability("clock timezone UTC minus 00:00:00")
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertIn("残缺", cap.summary)

    def test_timezone_none(self):
        self.assertEqual(sc.timezone_capability("sysname foo").state, sc.NONE)

    def test_ntp_ok(self):
        cap = sc.ntp_capability(_26_CONFIG)
        self.assertEqual(cap.state, sc.OK)
        self.assertEqual(cap.detail["ntp_servers"], ["192.127.8.2"])

    def test_ntp_partial_when_only_disable_lines(self):
        # 11-07 普查实测：1 台只有 `ntp-service ipv6 server disable` 一类行。
        cap = sc.ntp_capability("ntp-service ipv6 server disable")
        self.assertEqual(cap.state, sc.PARTIAL)

    def test_ntp_none(self):
        self.assertEqual(sc.ntp_capability("sysname foo").state, sc.NONE)


class JudgeTests(unittest.TestCase):
    def test_stale_backup_still_judges_but_flags(self):
        """2026-11-08 改：超龄备份照常判（全网备份可能普遍超龄，藏掉=页面没用），
        只把 stale 旗标交给调用方红显。无备份的行才整行 no_backup。"""
        judged = sc.judge(_26_CONFIG, firmware=_R010,
                          backup_at=_NOW - timedelta(days=8), now=_NOW)
        self.assertTrue(judged["backup_stale"])
        self.assertEqual(judged["capabilities"]["ntp_server"].state, sc.OK)
        self.assertEqual(judged["capabilities"]["syslog_center"].state, sc.OK)

    def test_missing_backup_degrades_whole_row(self):
        judged = sc.judge(None, firmware=_R010, backup_at=None, now=_NOW)
        self.assertFalse(judged["backup_stale"])   # 没有 = 不叫超龄，是压根没有
        self.assertEqual(judged["capabilities"]["trap_send"].state, sc.NO_BACKUP)

    def test_fresh_backup_judges_normally(self):
        judged = sc.judge(_26_CONFIG, firmware=_R010,
                          backup_at=_FRESH, now=_NOW)
        self.assertFalse(judged["backup_stale"])
        self.assertEqual(judged["capabilities"]["ntp_server"].state, sc.OK)
        self.assertEqual(judged["capabilities"]["syslog_center"].state, sc.OK)

    def test_capability_json_shape(self):
        cap = sc.trap_capability(_26_CONFIG, firmware=_R010)
        data = sc.capability_json(cap)
        self.assertEqual(set(data), {"code", "state", "pushable", "summary", "detail"})


class ConfigEvidenceTests(unittest.TestCase):
    """§30.11（2026-11-09）：配置「版本时间」与「核实时刻」必须分开。

    真实事故：一键备份 76 台只有 2 台内容变了（新版本行），其余 74 台因
    checksum 判重不写新行，`backup_at` 停在 21 天前 → 能力页把 72 台刚核对
    过的设备标成「超龄，能力读数不可当真」。
    """

    _OLD = _NOW - timedelta(days=21)

    def test_unchanged_config_verified_recently_is_not_stale(self):
        judged = sc.judge(_26_CONFIG, firmware=_R010,
                          backup_at=self._OLD,
                          verified_at=_NOW - timedelta(minutes=10), now=_NOW)
        self.assertFalse(judged["backup_stale"])
        self.assertTrue(judged["unchanged_verified"])
        self.assertEqual(judged["evidence_at"], _NOW - timedelta(minutes=10))
        # 核实过不等于可以伪造版本时间；判据文本仍是那份旧备份原文。
        self.assertEqual(judged["backup_at"], self._OLD)
        self.assertEqual(judged["capabilities"]["ntp_server"].state, sc.OK)

    def test_both_timestamps_old_is_still_stale(self):
        """一键备份没覆盖到的台（读失败/跳过）不会被洗白。"""
        judged = sc.judge(_26_CONFIG, firmware=_R010,
                          backup_at=_NOW - timedelta(days=30),
                          verified_at=_NOW - timedelta(days=10), now=_NOW)
        self.assertTrue(judged["backup_stale"])
        self.assertTrue(judged["unchanged_verified"])
        self.assertEqual(judged["evidence_at"], _NOW - timedelta(days=10))
        self.assertEqual(judged["evidence_age_days"], 10.0)

    def test_verification_earlier_than_version_cannot_backdate(self):
        """更早的核实证明不了后来才插入的备份行，证据不许倒退。"""
        judged = sc.judge(_26_CONFIG, firmware=_R010,
                          backup_at=_NOW - timedelta(days=2),
                          verified_at=_NOW - timedelta(days=20), now=_NOW)
        self.assertFalse(judged["unchanged_verified"])
        self.assertEqual(judged["evidence_at"], _NOW - timedelta(days=2))
        self.assertFalse(judged["backup_stale"])

    def test_no_backup_has_no_evidence_even_if_verified(self):
        judged = sc.judge(None, firmware=_R010, backup_at=None,
                          verified_at=_NOW, now=_NOW)
        self.assertIsNone(judged["evidence_at"])
        self.assertIsNone(judged["evidence_age_days"])
        self.assertFalse(judged["backup_stale"])
        self.assertEqual(judged["capabilities"]["trap_send"].state, sc.NO_BACKUP)

    def test_without_verified_at_keeps_legacy_behavior(self):
        """老调用方不传核实时刻时退回只看版本时间的判法，保持兼容。"""
        judged = sc.judge(_26_CONFIG, firmware=_R010,
                          backup_at=_NOW - timedelta(days=8), now=_NOW)
        self.assertTrue(judged["backup_stale"])
        self.assertFalse(judged["unchanged_verified"])
        self.assertEqual(judged["evidence_at"], _NOW - timedelta(days=8))

    def test_threshold_is_strictly_greater_than_seven_days(self):
        self.assertFalse(sc.judge(
            _26_CONFIG, firmware=_R010,
            backup_at=_NOW - timedelta(days=7), now=_NOW)["backup_stale"])
        self.assertTrue(sc.judge(
            _26_CONFIG, firmware=_R010,
            backup_at=_NOW - timedelta(days=7, seconds=1), now=_NOW)["backup_stale"])

    def test_future_verification_is_clamped_but_reported_as_is(self):
        judged = sc.judge(_26_CONFIG, firmware=_R010,
                          backup_at=self._OLD,
                          verified_at=_NOW + timedelta(days=3), now=_NOW)
        self.assertEqual(judged["evidence_at"], _NOW)
        self.assertFalse(judged["backup_stale"])
        self.assertEqual(judged["verified_at"], _NOW + timedelta(days=3))


class CauseAndRemediationTests(unittest.TestCase):
    """残缺归因（丢失 vs 未配置过）+ 修复参考（字典 / 同固件真实行）。

    2026-11-08 第二轮拍板：残缺有两种成因，只看最新备份分不开；修复不靠
    「从备份还原」，要按缺的件从已知固件版本配置命令里找记录定点下发。
    """

    def test_cause_lost_when_history_was_ok(self):
        # 历史上 syslog 判过 ok → 现在残缺归「疑似配置丢失」。
        self.assertEqual(
            sc.cause_for("syslog_center", sc.PARTIAL, [_26_CONFIG]),
            sc.CAUSE_LOST)

    def test_cause_never_when_history_never_ok(self):
        self.assertEqual(
            sc.cause_for("ntp_server", sc.NONE, ["sysname foo"]),
            sc.CAUSE_NEVER)

    def test_cause_unknown_without_history(self):
        self.assertEqual(sc.cause_for("trap_send", sc.PARTIAL, []),
                         sc.CAUSE_UNKNOWN)

    def test_cause_none_for_ok_and_no_backup(self):
        self.assertIsNone(sc.cause_for("ntp_server", sc.OK, ["whatever"]))
        self.assertIsNone(sc.cause_for("trap_send", sc.NO_BACKUP, []))

    def test_trap_remediation_maps_missing_pieces(self):
        # .26 基线形态：缺 notify-view / target-host 未指向。
        with patch.dict("os.environ", {"TRAP_RECEIVE_ADDRESS": "192.127.32.11"}):
            cap = sc.trap_capability(_26_CONFIG, firmware=_R010)
        # §30.15：IFNET 已不在离线缺件里（降为 detail.unverified），但字典映射
        # **必须保留**——在线核对读到 Current=off 时，修复参考仍要能给出这条命令。
        self.assertNotIn("IFNET 开关", cap.detail["missing"])
        self.assertIn("IFNET 开关", cap.detail["unverified"])
        rem = sc.trap_remediation(
            list(cap.detail["missing"]) + ["IFNET 开关"], _R010)
        self.assertTrue(rem["profiled"])
        self.assertFalse(rem["executable"])            # 恒不可执行
        self.assertTrue(rem["verification_pending"])
        self.assertTrue(rem["hazards"])                # 台账随草案走
        mapped = {item["missing"] for item in rem["items"]}
        self.assertIn("notify-view", mapped)
        self.assertIn("IFNET 开关", mapped)
        self.assertTrue(any(m.startswith("target-host") for m in mapped))
        by_missing = {item["missing"]: item for item in rem["items"]}
        enable = by_missing["IFNET 开关"]
        self.assertEqual(enable["command"],
                         "snmp-agent trap enable feature-name IFNET")
        self.assertEqual(enable["undo"],
                         "undo snmp-agent trap enable feature-name IFNET")
        self.assertIn("残留", rem["undo_note"])         # 撤销残留警示必须随行

    def test_trap_remediation_unprofiled_firmware_refuses(self):
        rem = sc.trap_remediation(["notify-view"], "V999R999")
        self.assertFalse(rem["profiled"])
        self.assertEqual(rem["reason"], "firmware_not_profiled")
        self.assertEqual(rem["items"], [])

    def test_peer_reference_prefers_own_history_then_peer(self):
        # 同固件没有样本时退不出去；先找本机历史（丢失前的原值）。
        lost_line = "ntp-service unicast-server 192.127.8.9"
        rem = sc.peer_reference_for("ntp_server", _R010, [],
                                    own_historical=[lost_line])
        self.assertEqual(rem["source"], "backup_history")
        self.assertEqual(rem["reference_lines"], [lost_line])
        self.assertFalse(rem["executable"])
        # 本机历史没有 → 同固件具备设备的最新备份行。
        peer = sc.peer_reference_for(
            "clock_timezone", _R010, [("另一台", _26_CONFIG)])
        self.assertEqual(peer["source"], "peer_backup")
        self.assertEqual(peer["reference_switch"], "另一台")
        self.assertTrue(peer["reference_lines"][0].startswith("clock timezone"))

    def test_peer_reference_none_when_no_sample(self):
        self.assertIsNone(
            sc.peer_reference_for("syslog_center", _R010,
                                  [("空台", "sysname foo")]))


class PushRouteTests(unittest.TestCase):
    """缺件 → 指令包的映射（Phase B：可下发角标接成动作入口）。

    口径：**可下发 = 缺的件真被某个包覆盖**。并集白名单会虚报——只在
    trap-target 白名单的固件（如 R024）缺 notify-view 时产品补不了。
    真实白名单（2026-11-09）：`trap-target` = {R024}，
    `snmp-link-trap` = {R010, R021C01}——**没有固件同时在两个包里**
    （.26 上 pack-1 走的是例外通道，不进白名单）。
    """

    def _env(self, address="192.127.32.11"):
        return patch.dict("os.environ", {"TRAP_RECEIVE_ADDRESS": address})

    def test_order_is_link_trap_first_when_both_needed(self):
        # 白名单里没有固件同时在两包，用假包集钉死顺序口径：feature 开关的包
        # 必须在前（.26 实证：缺 notify-view 时 pack 1 直接 refused）。
        import types

        fake = {
            "snmp-link-trap": types.SimpleNamespace(
                tested_firmwares=frozenset({_R010}),
                requires_risk_confirmation=True),
            "trap-target": types.SimpleNamespace(
                tested_firmwares=frozenset({_R010}),
                requires_risk_confirmation=False),
        }
        with patch.dict(sc.cp.PACKS, fake, clear=True):
            route = sc.push_route(
                ["notify-view", "IFNET 开关", "target-host"], _R010)
        self.assertEqual(route["order"], ["snmp-link-trap", "trap-target"])
        by_id = {p["id"]: p for p in route["packs"]}
        self.assertEqual(by_id["snmp-link-trap"]["items"],
                         ["notify-view", "IFNET 开关"])
        self.assertEqual(by_id["trap-target"]["items"], ["target-host"])
        self.assertEqual(route["uncovered"], [])
        # feature 级 enable 撤销留残留 ⇒ 该包票据必须显式风险确认。
        self.assertTrue(by_id["snmp-link-trap"]["requires_risk_confirmation"])
        self.assertFalse(by_id["trap-target"]["requires_risk_confirmation"])

    def test_target_host_variant_prefix_matches(self):
        # 「未指向 NetPulse（现为 …）」是 target-host 的变体，不许漏映射。
        route = sc.push_route(
            ["target-host 未指向 NetPulse（现为 10.9.9.9）"], _R024)
        self.assertEqual(route["order"], ["trap-target"])

    def test_firmware_outside_pack_whitelist_goes_uncovered(self):
        # R023 不在任何包白名单：一件都不可下发，不许预选。
        route = sc.push_route(["notify-view", "target-host"], _R023)
        self.assertEqual(route["order"], [])
        self.assertEqual(route["uncovered"], ["notify-view", "target-host"])

    def test_r010_link_gap_pushable_but_target_host_not(self):
        # R010 只在 snmp-link-trap 白名单：feature 类可推，target-host 不可推
        # （pack 1 白名单里没有这一代）——两种项必须分开算。
        route = sc.push_route(["notify-view", "target-host"], _R010)
        self.assertEqual(route["order"], ["snmp-link-trap"])
        self.assertEqual(route["uncovered"], ["target-host"])

    def test_r024_not_pushable_when_only_gap_is_notify_view(self):
        # R024 只在 trap-target 白名单：target-host 已就绪、只剩 notify-view
        # 时没有任何包能补 —— 并集口径会说「可下发」，那是虚报。
        config = _26_CONFIG.replace(
            "10.9.9.9", "192.127.32.11").replace(
            "snmp-agent trap disable", "snmp-agent trap enable")
        with self._env():
            cap = sc.trap_capability(config, firmware=_R024)
        self.assertEqual(cap.state, sc.PARTIAL)
        self.assertIn("notify-view", cap.detail["missing"])
        self.assertNotIn("target-host", cap.detail["missing"])
        self.assertEqual(cap.detail["push"]["order"], [])
        self.assertFalse(cap.pushable)

    def test_r024_pushable_when_target_host_is_the_gap(self):
        # 同一代固件：缺的是 target-host（pack 1 能补）→ 可下发。
        # §30.26：这份 fixture 必须**同时**给 mib-view 行。原来只补了 group 行的
        # notify-view 却没有任何 mib-view 覆盖，按 pack-1 自己的前置是
        # `view_not_covering_trap`（refused）——那条用例钉的其实是虚报，不是就绪。
        config = _26_CONFIG.replace(
            "privacy read-view HWview",
            "privacy read-view HWview notify-view HWview").replace(
            "snmp-agent trap disable", "snmp-agent trap enable") \
            + "\nsnmp-agent mib-view included HWview 1.3.6.1"
        with self._env():
            cap = sc.trap_capability(config, firmware=_R024)
        self.assertEqual(len(cap.detail["missing"]), 1)
        self.assertTrue(cap.detail["missing"][0].startswith("target-host"))
        self.assertEqual(cap.detail["push"]["order"], ["trap-target"])
        self.assertTrue(cap.pushable)

    def test_group_line_without_notify_view_is_a_gap_even_when_view_covers(self):
        """§30.26：现场 820/822 形态——group 行没有 notify-view 实参数，
        但 `mib-view included HWview iso` 覆盖了整棵树。离线覆盖为真**不等于**
        pack-1 前置通过；缺件必须仍列 notify-view，两包都认的固件按
        「先 pack-2 后 pack-1」给顺序。
        """
        config = _cfg(
            "snmp-agent sys-info version v3",
            "snmp-agent usm-user v3 u1 group nms01",
            "snmp-agent group v3 nms01 privacy read-view HWview",
            "snmp-agent mib-view included HWview iso",
            "clock timezone BJ add 08:00:00",
        )
        with self._env():
            cap = sc.trap_capability(config, firmware="V100R006C05")
        self.assertIsNone(cap.detail["notify_view"])
        self.assertTrue(cap.detail["view_covers_trap"])   # 覆盖照旧展示，但不冒充就绪
        self.assertEqual(cap.detail["missing"], ["notify-view", "target-host"])
        self.assertEqual(cap.detail["push"]["order"],
                         ["snmp-link-trap", "trap-target"])

    def test_pack1_not_preselected_when_its_prereqs_are_uncovered(self):
        """§30.26：固件只认 pack-1，同时缺「pack-2 才能补的前置」与 target-host。
        逐项映射会给出 order=['trap-target']，但 pack-1 的前置必然 refused ⇒
        不许预选；两件都进 uncovered。
        """
        route = sc.push_route(["notify-view", "target-host"], _R024)
        self.assertEqual(route["order"], [])
        self.assertEqual(route["uncovered"], ["notify-view", "target-host"])

    def test_notify_view_present_but_view_not_covering_is_not_ready(self):
        """group 行有实参数、mib-view 却不覆盖：pack-1 前置拒在
        `view_not_covering_trap`，页面同样不许说「可下发」。
        """
        config = _26_CONFIG.replace(
            "privacy read-view HWview",
            "privacy read-view HWview notify-view HWview").replace(
            "snmp-agent trap disable", "snmp-agent trap enable").replace(
            "10.9.9.9", "192.127.32.11")
        with self._env():
            cap = sc.trap_capability(config, firmware=_R024)
        self.assertIn("notify-view", cap.detail["missing"])
        self.assertEqual(cap.detail["push"]["order"], [])
        self.assertFalse(cap.pushable)

    def test_ok_device_has_empty_route(self):
        config = _26_CONFIG.replace(
            "snmp-agent trap disable", "snmp-agent trap enable").replace(
            "10.9.9.9", "192.127.32.11").replace(
            "privacy read-view HWview", "privacy read-view HWview notify-view HWview") \
            + "\nsnmp-agent mib-view included HWview 1.3.6.1" \
            + "\nsnmp-agent trap enable feature-name IFNET"
        with self._env():
            cap = sc.trap_capability(config, firmware=_R010)
        self.assertEqual(cap.state, sc.OK)
        self.assertFalse(cap.pushable)
        self.assertEqual(cap.detail["push"]["order"], [])


if __name__ == "__main__":
    unittest.main()


class EndpointTests(unittest.TestCase):
    """端点层：路由在位、汇总口径正确、无备份的行降级。"""

    def _app(self, engine):
        from fastapi import FastAPI
        from fastapi.responses import JSONResponse

        from netpulse import httpapi_protected
        from netpulse.errors import ApiError

        probe = FastAPI()

        @probe.exception_handler(ApiError)
        async def on_api_error(_request, exc):
            return JSONResponse({"code": exc.status, "message": exc.message},
                                status_code=exc.status)

        for key, value in {"engine": engine, "keys": ["k"], "master_raw": b"raw",
                           "clock": lambda: datetime.now(timezone.utc),
                           "redis": None}.items():
            setattr(probe.state, key, value)
        for route in httpapi_protected.protected.routes:
            if getattr(route, "path", "").startswith("/api/v1/switch-capabilities"):
                probe.router.routes.append(route)
        return probe

    def _seed(self, engine):
        from sqlalchemy.orm import Session as OrmSession

        from netpulse.models import ConfigBackup, Switch, SwitchStatusModel

        from netpulse.db import utcnow
        with OrmSession(engine) as session:
            # `last_collect_time` 故意设成 3 天前：**在线不许再看它**（那是配置采集
            # 的节奏）。live 在线只由状态探测样本决定。
            live = Switch(name="4#3F_ICN", ip_address="192.127.241.26",
                          firmware_version=_R010,
                          last_collect_time=utcnow() - timedelta(days=3))
            ghost = Switch(name="5#1F_ICN", ip_address="192.127.241.14",
                           firmware_version=_R010,
                           last_collect_time=utcnow())
            session.add_all([live, ghost])
            session.flush()
            session.add(SwitchStatusModel(
                switch_id=live.id, observed_at=utcnow(), state="online",
                state_since=utcnow()))
            session.add(ConfigBackup(switch_id=live.id, content=_26_CONFIG,
                                     created_at=utcnow()))
            session.commit()
            return live.id, ghost.id

    def test_rows_summary_and_degradation(self):
        import json as _json

        from asgi_support import call  # noqa: E402
        from netpulse import httpapi_protected
        from netpulse.models import Base

        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool

        engine = self.engine
        app = self._app(engine)
        with mock.patch.object(httpapi_protected, "user_from_session",
                               return_value=mock.Mock(username="alice")):
            status, _, body = call(app, method="GET",
                                   path="/api/v1/switch-capabilities",
                                   headers={"authorization": "Bearer t"})
        self.assertEqual(status, 200)
        data = _json.loads(body)["data"]
        self.assertEqual(data["summary"]["total"], 2)
        self.assertEqual(data["summary"]["online"], 1)
        self.assertEqual(data["summary"]["offline"], 0)
        self.assertEqual(data["summary"]["status_unknown"], 1)   # 从未采到
        self.assertEqual(data["summary"]["stale_backup"], 1)
        by_id = {row["switch_id"]: row for row in data["rows"]}
        # live 的 last_collect_time 是 3 天前，但状态探测新鲜 → 仍算在线。
        # **这条就是 2026-11-09 那次口径分裂的回归钉子**（能力页原来只看采集节奏）。
        self.assertTrue(by_id[self.live_id]["online"])
        self.assertEqual(by_id[self.live_id]["reach"], "online")
        self.assertTrue(by_id[self.live_id]["status_fresh"])
        self.assertIsNotNone(by_id[self.live_id]["status_at"])
        # ghost 的 last_collect_time 是刚才，但没有状态样本 → 不知道，不叫在线。
        self.assertFalse(by_id[self.ghost_id]["online"])
        self.assertEqual(by_id[self.ghost_id]["reach"], "never")
        self.assertFalse(by_id[self.ghost_id]["status_fresh"])
        self.assertIsNone(by_id[self.ghost_id]["status_at"])
        live_caps = by_id[self.live_id]["capabilities"]
        # .26 基线形态：残缺（缺 notify-view 等）、固件在白名单 → 可下发角标真
        self.assertEqual(live_caps["trap_send"]["state"], sc.PARTIAL)
        self.assertTrue(live_caps["trap_send"]["pushable"])
        self.assertEqual(live_caps["ntp_server"]["state"], sc.OK)
        ghost_caps = by_id[self.ghost_id]["capabilities"]
        self.assertEqual(ghost_caps["trap_send"]["state"], sc.NO_BACKUP)
        self.assertFalse(ghost_caps["trap_send"]["pushable"])
        self.assertFalse(by_id[self.ghost_id]["online"])
        # 归因 + 修复参考：只有一份备份（无历史）→ unknown；trap 残缺
        # 给出字典修复参考（R010 已建档）。
        self.assertEqual(live_caps["trap_send"]["cause"], sc.CAUSE_UNKNOWN)
        self.assertEqual(live_caps["ntp_server"]["cause"], None)   # 具备不归因
        rem = live_caps["trap_send"]["remediation"]
        self.assertTrue(rem["profiled"])
        self.assertFalse(rem["executable"])
        self.assertTrue(rem["items"])
        self.assertIsNone(live_caps["ntp_server"]["remediation"])

    def test_recent_verification_clears_stale_without_faking_version(self):
        """§30.11 回归钉子：一键备份里「配置未变」的台不许再被标超龄。

        把 live 的备份行改到 21 天前、核实时刻改到 10 分钟前（正是
        `store_config_backup` 判重不插行 + `last_backup_time` 仍刷新的形态）。
        """
        import json as _json

        from netpulse import httpapi_protected
        from netpulse.db import utcnow
        from netpulse.models import ConfigBackup, Switch
        from sqlalchemy.orm import Session as OrmSession

        old = utcnow() - timedelta(days=21)
        checked = utcnow() - timedelta(minutes=10)
        with OrmSession(self.engine) as session:
            session.query(ConfigBackup).filter_by(switch_id=self.live_id) \
                .update({"created_at": old})
            session.query(Switch).filter_by(id=self.live_id) \
                .update({"last_backup_time": checked})
            session.commit()
        app = self._app(self.engine)
        with mock.patch.object(httpapi_protected, "user_from_session",
                               return_value=mock.Mock(username="alice")):
            status, _, body = call(app, method="GET",
                                   path="/api/v1/switch-capabilities",
                                   headers={"authorization": "Bearer t"})
        self.assertEqual(status, 200)
        data = _json.loads(body)["data"]
        row = {r["switch_id"]: r for r in data["rows"]}[self.live_id]
        self.assertFalse(row["backup_stale"])
        self.assertTrue(row["unchanged_verified"])
        self.assertIsNotNone(row["verified_at"])
        self.assertIsNotNone(row["evidence_at"])
        # 版本时间如实保留 21 天前，没被核实时刻覆盖（不许伪造备份）。
        self.assertLess(row["backup_at"], row["verified_at"])
        self.assertEqual(row["evidence_at"], row["verified_at"])
        self.assertEqual(row["evidence_age_days"], 0.0)
        # 汇总只剩 ghost 的「缺备份」，live 不再算超龄。
        self.assertEqual(data["summary"]["stale_backup"], 1)

    def test_device_not_covered_by_batch_stays_stale(self):
        """没核对过（核实时刻比版本还老）的设备不能被顺手洗白。"""
        import json as _json

        from netpulse import httpapi_protected
        from netpulse.db import utcnow
        from netpulse.models import ConfigBackup, Switch
        from sqlalchemy.orm import Session as OrmSession

        with OrmSession(self.engine) as session:
            session.query(ConfigBackup).filter_by(switch_id=self.live_id) \
                .update({"created_at": utcnow() - timedelta(days=21)})
            session.query(Switch).filter_by(id=self.live_id) \
                .update({"last_backup_time": utcnow() - timedelta(days=30)})
            session.commit()
        app = self._app(self.engine)
        with mock.patch.object(httpapi_protected, "user_from_session",
                               return_value=mock.Mock(username="alice")):
            status, _, body = call(app, method="GET",
                                   path="/api/v1/switch-capabilities",
                                   headers={"authorization": "Bearer t"})
        data = _json.loads(body)["data"]
        row = {r["switch_id"]: r for r in data["rows"]}[self.live_id]
        self.assertTrue(row["backup_stale"])
        self.assertFalse(row["unchanged_verified"])
        self.assertEqual(data["summary"]["stale_backup"], 2)

    def test_endpoint_uses_last_backup_time_as_evidence(self):
        """源码级 ratchet：不许有人把判据改回只看 `backup.created_at`。"""
        import inspect

        from netpulse import httpapi_protected

        src = inspect.getsource(httpapi_protected.switch_capability_list)
        self.assertIn("verified_at=sw.last_backup_time", src)
        self.assertIn("sw.last_backup_time", src)
        self.assertIn("def config_evidence", inspect.getsource(sc))

    def test_stale_status_is_unknown_not_offline(self):
        """状态样本过期 = 不知道，不许算进「失联」。"""
        import json as _json
        from datetime import datetime as _dt, timedelta as _td, timezone as _tz

        from netpulse import httpapi_protected
        from netpulse.models import SwitchStatusModel
        from sqlalchemy.orm import Session as OrmSession

        with OrmSession(self.engine) as session:
            row = session.query(SwitchStatusModel).filter_by(switch_id=self.live_id).one()
            row.observed_at = _dt.now(_tz.utc) - _td(days=1)
            session.commit()
        app = self._app(self.engine)
        with mock.patch.object(httpapi_protected, "user_from_session",
                               return_value=mock.Mock(username="alice")):
            status, _, body = call(app, method="GET",
                                   path="/api/v1/switch-capabilities",
                                   headers={"authorization": "Bearer t"})
        self.assertEqual(status, 200)
        data = _json.loads(body)["data"]
        by_id = {row["switch_id"]: row for row in data["rows"]}
        live = by_id[self.live_id]
        self.assertFalse(live["online"])
        self.assertFalse(live["status_fresh"])
        self.assertEqual(live["reach"], "online")     # 最后一次答话仍是可达
        self.assertIsNotNone(live["status_age_sec"])
        self.assertEqual(data["summary"]["online"], 0)
        self.assertEqual(data["summary"]["offline"], 0)        # 过期≠失联
        self.assertEqual(data["summary"]["status_unknown"], 2)

    def test_threshold_comes_from_collect_freshness(self):
        """阈值与设备状态页同一个数（`2 × max(P, 实测轮长)`），不另写窗口。"""
        import json as _json

        from netpulse import httpapi_protected

        app = self._app(self.engine)
        with mock.patch.object(httpapi_protected, "user_from_session",
                               return_value=mock.Mock(username="alice")):
            status, _, body = call(app, method="GET",
                                   path="/api/v1/switch-capabilities",
                                   headers={"authorization": "Bearer t"})
        data = _json.loads(body)["data"]
        self.assertIn("status_window_sec", data)
        self.assertGreaterEqual(data["status_window_sec"], 60)
        self.assertNotIn("online_window_sec", data)   # 采集窗口口径已退役

    def test_historical_backups_are_capped_per_switch(self):
        """§30.28 D1：能力页归因每台只留最近 `_HISTORICAL_KEEP` 份历史正文，
        避免备份持续增长导致无界读入。"""
        from netpulse import httpapi_protected

        historical: dict = {}
        for i in range(10):
            httpapi_protected._append_historical(
                historical, mock.Mock(switch_id=1, content=f"backup-{i}"))
        bucket = historical[1]
        self.assertEqual(len(bucket), httpapi_protected._HISTORICAL_KEEP,
                         "每台历史份数必须封顶，否则备份增长无界")
        self.assertEqual(bucket, [f"backup-{i}" for i in range(
            httpapi_protected._HISTORICAL_KEEP)],
            "保留的应是最近的 N 份（id 升序遍历，后到的更旧）")

    def test_online_definition_is_shared_with_status_page(self):
        """在线判据必须与「设备状态」页同源（同一把尺子），不许各写各的。

        2026-11-09 用户对出来：状态页 76 在线、能力页 4 在线。成因是后者按
        `last_collect_time`（配置采集节奏）判在线。这条把「共用 reach_of」钉住。
        """
        import inspect

        from netpulse import httpapi_protected, status_service

        src = inspect.getsource(httpapi_protected.switch_capability_list)
        self.assertIn("st.reach_of", src)
        self.assertNotIn("ONLINE_WINDOW_SEC", src)
        self.assertIn("def reach_of", inspect.getsource(status_service))
        # 阈值也必须是 `freshness()` 算的那个（与状态页横幅同一个数）。
        self.assertIn("status_threshold", src)

    def setUp(self):
        from netpulse.models import Base

        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool

        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.live_id, self.ghost_id = self._seed(self.engine)

    def tearDown(self):
        self.engine.dispose()
