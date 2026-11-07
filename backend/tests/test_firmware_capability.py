"""钉住「按固件把三关摆在一起」的只读能力自查，以及它**永远不放行**这件事。

用例取自 2026-11-07 的 13 种固件只读普查与 `.26` 单变量实验：
`FMRuMngRuPortLink*` 在 13 种固件里的 11 种上不存在、YunShan 用全小写、
`notify-view` 是出站硬阻塞、慢固件建链要 ≥30s。
"""

import unittest

from netpulse import config_pack as cp
from netpulse import firmware_capability as fc
from netpulse import firmware_profiles as fp
from netpulse import trap_readiness as tr

LIVE_FW = "V200R010C00SPC600"
YUNSHAN_FW = "V600R023C00SPC500"
SLOW_FW = "V200R019C10SPC500"

#: 一关不缺的**文本**形状。注意它只是文本：engineID 实时值仍必须现场读回。
CONFIG = """#
snmp-agent sys-info version v3
snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview
snmp-agent mib-view included HWview internet
snmp-agent usm-user v3 u1
snmp-agent usm-user v3 u1 group nms01
snmp-agent trap enable
snmp-agent target-host trap address udp-domain 10.0.0.9 params securityname u1 v3 privacy
"""

NO_NOTIFY_VIEW = CONFIG.replace(" notify-view HWview", "")
TRAP_DISABLED = CONFIG.replace("snmp-agent trap enable", "snmp-agent trap disable")

TRAP_ALL = """Feature name: IFNET
Trap number : 15
------------------------------------------------------------------------------
Trap name                       Default switch status   Current switch status
linkDown                        off                     on
linkUp                          off                     on
------------------------------------------------------------------------------
"""

YUNSHAN_TRAP_ALL = "Feature name: IFNET\nlinkdown   off   on\nlinkup   off   on\n"


class ReportShapeTests(unittest.TestCase):
    def test_shape_and_constant_gates(self):
        report = fc.capability_report(LIVE_FW, config_text=CONFIG,
                                      trap_all_text=TRAP_ALL)
        self.assertEqual(fc.VERDICT, report["verdict"])
        self.assertTrue(report["profiled"])
        self.assertEqual(fp.LIVE_PROBE, report["evidence_level"])
        self.assertFalse(report["executable"])
        self.assertTrue(report["verification_pending"])
        self.assertIn("NOT an outbound-readiness verdict", report["scope"])
        self.assertEqual(set(report["checks"]), {
            "firmware_profile", "link_feature_switch", "notify_view",
            "global_trap_switch", "live_engine_id",
            "feature_switch_reversibility"})
        # 实时 engineID 不在这份文本里 ⇒ 永远是 unknown，不许被折成 pass。
        self.assertEqual("unknown", report["checks"]["live_engine_id"]["status"])
        self.assertIn("live_engine_id", report["gaps"])

    def test_dictionary_beats_hardcoded_names(self):
        """13 种里 11 种没有 FMRuMngRu*，硬编码查出来必须全 None。"""
        report = fc.capability_report(LIVE_FW, config_text=CONFIG,
                                      trap_all_text=TRAP_ALL)
        self.assertEqual({name: None for name in cp.LINK_FEATURES},
                         report["hardcoded_link_features"])
        self.assertEqual(["linkDown", "linkUp"],
                         report["feature_switches"]["expected_names"])
        self.assertTrue(report["feature_switches"]["link_feature_ready"])
        self.assertEqual("pass", report["checks"]["link_feature_switch"]["status"])
        self.assertEqual(6, len(report["read_commands"]))

    def test_yunshan_lowercase_is_not_a_miss(self):
        report = fc.capability_report(YUNSHAN_FW, config_text=CONFIG,
                                      trap_all_text=YUNSHAN_TRAP_ALL)
        self.assertTrue(report["feature_switches"]["link_feature_ready"])
        self.assertFalse(report["feature_switches"]["case_mismatch"])
        self.assertEqual("pass", report["checks"]["link_feature_switch"]["status"])
        # `config_pack` 的通用解析器也修好了大小写：以前这里静默返回 None。
        self.assertEqual(("off", "on"), cp.trap_feature_state(YUNSHAN_TRAP_ALL, "linkUp"))

    def test_missing_trap_all_is_unknown_not_off(self):
        report = fc.capability_report(LIVE_FW, config_text=CONFIG)
        item = report["checks"]["link_feature_switch"]
        self.assertEqual("unknown", item["status"])
        self.assertIn("不猜", item["detail"])
        self.assertIn("link_feature_switch", report["gaps"])

    def test_target_host_is_observed_not_a_gate(self):
        report = fc.capability_report(LIVE_FW, config_text=CONFIG,
                                      trap_all_text=TRAP_ALL)
        self.assertEqual(1, len(report["target_host_entries"]))
        self.assertEqual("u1", report["target_host_entries"][0]["user"])
        self.assertNotIn("target_host", report["checks"])


class RefusalTests(unittest.TestCase):
    def test_unprofiled_firmware_refuses_without_extrapolation(self):
        report = fc.capability_report("NO-SUCH-FW", config_text=CONFIG,
                                      trap_all_text=TRAP_ALL)
        self.assertFalse(report["profiled"])
        self.assertEqual(fp.NOT_TESTED, report["evidence_level"])
        self.assertEqual("fail", report["checks"]["firmware_profile"]["status"])
        self.assertEqual([], report["read_commands"])
        self.assertEqual({}, report["write_drafts"]["commands"])
        self.assertFalse(report["executable"])

    def test_notify_view_gap_keeps_the_unverified_draft(self):
        report = fc.capability_report(LIVE_FW, config_text=NO_NOTIFY_VIEW,
                                      trap_all_text=TRAP_ALL)
        self.assertEqual("fail", report["checks"]["notify_view"]["status"])
        self.assertEqual(tr.ONE_LINE_CANDIDATE, report["config"]["verdict"])
        self.assertIn("notify-view", report["checks"]["notify_view"]["draft"])
        self.assertIn("notify_view", report["gaps"])

    def test_all_checks_passing_still_does_not_enable_execution(self):
        """这是整组用例的核心：把三关全喂成 pass，报告也绝不变成下发许可。"""
        report = fc.capability_report(LIVE_FW, config_text=CONFIG,
                                      trap_all_text=TRAP_ALL)
        self.assertTrue(any(v["status"] == "pass" for v in report["checks"].values()))
        self.assertFalse(report["write_drafts"]["executable"])
        self.assertTrue(report["write_drafts"]["verification_pending"])
        self.assertFalse(report["executable"])
        self.assertEqual(fc.VERDICT, report["verdict"])

    def test_reversibility_is_refused_from_historical_evidence(self):
        """不是「再写一次试试」，而是把 10-14 事故的否证直接摆进报告。"""
        report = fc.capability_report(LIVE_FW, config_text=CONFIG,
                                      trap_all_text=TRAP_ALL)
        item = report["checks"]["feature_switch_reversibility"]
        self.assertEqual("fail", item["status"])
        self.assertIn("2026-10-14-trap-readonly", item["evidence"])
        self.assertIn("feature_switch_reversibility", report["gaps"])
        self.assertIn("undo_feature_switch_leaves_residue",
                      report["write_drafts"]["blocking_hazards"])
        self.assertIn("help_probe_can_execute",
                      report["write_drafts"]["blocking_hazards"])
        self.assertEqual(4, len(report["write_hazards"]))

    def test_every_firmware_report_is_non_executable(self):
        for fw in fp.all_profiles():
            with self.subTest(fw=fw):
                report = fc.capability_report(fw, config_text=CONFIG,
                                              trap_all_text=TRAP_ALL)
                self.assertFalse(report["executable"])
                self.assertFalse(report["write_drafts"]["executable"])


class SwitchShapeTests(unittest.TestCase):
    def test_global_switch_three_shapes(self):
        for text, expected in ((CONFIG, "pass"), (TRAP_DISABLED, "fail"),
                               (NO_NOTIFY_VIEW.replace("snmp-agent trap enable\n", ""),
                                "unknown")):
            with self.subTest(expected=expected):
                report = fc.capability_report(LIVE_FW, config_text=text,
                                              trap_all_text=TRAP_ALL)
                self.assertEqual(expected,
                                 report["checks"]["global_trap_switch"]["status"])

    def test_slow_firmware_exposes_connection_timeout(self):
        report = fc.capability_report(SLOW_FW, config_text=CONFIG,
                                      trap_all_text=TRAP_ALL)
        self.assertEqual(30, report["connection"]["min_conn_timeout_sec"])
        self.assertIn("假失联", report["connection"]["detail"])

    def test_unmeasured_connection_is_none_not_15(self):
        report = fc.capability_report(LIVE_FW, config_text=CONFIG)
        self.assertIsNone(report["connection"]["min_conn_timeout_sec"])
        self.assertIn("显式决定", report["connection"]["detail"])


if __name__ == "__main__":
    unittest.main()
