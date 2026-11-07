"""钉住固件命令字典的三件事：证据分级、精确匹配、以及「草案恒不可执行」。

## 用例来自 2026-11-07 的只读普查（不是拍脑袋写的形状）

- 13 种固件 / 77 台；**11 种真机实测、2 种 SSH 全网段不可达**（标 `backup_only`）。
- `FMRuMngRuPortLinkUp/Down` 只在 **2 种**固件（R021C10 / R024）上读到，
  而 `config_pack.LINK_FEATURES` 把它当成全网判据 ⇒ 硬编码覆盖不足。
- V600R023（YunShan）的链路 trap 名是**全小写** `linkup`/`linkdown`，
  `config_pack.trap_feature_state()` 的精确匹配会失配。
- 3 种固件**同固件内部**语法不一致（mib-view 根 / 全局开关 / 缩进）。

`NoExpansionTests` 整组是为了防止「加了字典」被误读成「可以下发了」：
`config_pack.PACKS` 仍只有 `trap-target`，所有 `drafts()` 恒 `executable=False`。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from netpulse import config_pack as cp
from netpulse import firmware_profiles as fp

LIVE_FW = "V200R010C00SPC600"       # `.26`，单变量实验那台
YUNSHAN_FW = "V600R023C00SPC500"    # 小写 linkup/linkdown
R024_FW = "V200R024C00SPC500"       # 唯一在 TRAP_TESTED_FIRMWARES 里的
BACKUP_FW = "V200R019C10SPC500"     # 全网段不可达，只有备份推断

VRP5_TRAP_ALL = """Feature name: IFNET
Trap number : 15
------------------------------------------------------------------------------
Trap name                       Default switch status   Current switch status
hwIfFlowDown                    off                     off
linkDown                        off                     on
linkUp                          off                     on
------------------------------------------------------------------------------
"""


class DataShapeTests(unittest.TestCase):
    def test_data_file_loads_with_schema(self):
        profiles = fp.all_profiles()
        self.assertEqual(13, len(profiles))
        self.assertEqual(77, sum(p.device_count for p in profiles.values()))
        raw = json.loads(fp.DATA_FILE.read_text(encoding="utf-8"))
        self.assertEqual(fp.SCHEMA, raw["schema"])
        self.assertEqual(13, len(raw["profiles"]))

    def test_evidence_levels_are_11_live_2_backup(self):
        summary = fp.coverage()
        self.assertEqual({"live_probe": 11, "backup_only": 2, "not_tested": 0},
                         summary["by_evidence"])
        self.assertEqual(77, summary["device_count"])
        self.assertIn(BACKUP_FW, summary["backup_only_firmwares"])
        self.assertNotIn(BACKUP_FW, summary["live_firmwares"])

    def test_device_counts_match_firmware_distribution(self):
        # 与 switches 表里的真实分布逐项对齐，防生成脚本把数字写死。
        expected = {
            "V200R021C01SPC200": 26, "V200R021C10SPC600": 20,
            "V200R022C00SPC500": 8, "V200R019C10SPC500": 5,
            "V200R020C10SPC500": 4, "V200R019C00SPC500": 3,
            "V200R021C00SPC100": 3, "V100R006C05": 3,
            "V200R024C00SPC500": 1, "V200R011C10SPC600": 1,
            "V200R008C00SPC500": 1, "V600R023C00SPC500": 1,
            "V200R010C00SPC600": 1,
        }
        self.assertEqual(expected,
                         {fw: p.device_count for fw, p in fp.all_profiles().items()})

    def test_live_profiles_have_link_names_backup_ones_do_not(self):
        for fw, profile in fp.all_profiles().items():
            with self.subTest(fw=fw):
                if profile.evidence_level == fp.LIVE_PROBE:
                    self.assertEqual(2, len(profile.link_trap_names()), fw)
                    self.assertEqual(6, len(profile.read_commands), fw)
                else:
                    self.assertEqual((), profile.link_trap_names(), fw)
                    self.assertEqual((), profile.read_commands, fw)
                    self.assertEqual((), profile.verified_writes, fw)

    def test_three_firmwares_vary_internally(self):
        # 同版本号不保证同语法 ⇒ 字典不能替代逐台读 running config。
        self.assertEqual(
            ["V100R006C05", "V200R019C00SPC500", "V200R019C10SPC500"],
            fp.coverage()["dialect_varies_within_firmware"])

    def test_bad_schema_is_rejected_not_silently_accepted(self):
        fp.all_profiles.cache_clear()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps({"schema": "wrong", "profiles": {}}),
                            encoding="utf-8")
            with mock.patch.object(fp, "DATA_FILE", path):
                with self.assertRaises(ValueError):
                    fp.all_profiles()
        fp.all_profiles.cache_clear()


class ExactMatchTests(unittest.TestCase):
    def test_profile_for_is_exact_string(self):
        self.assertIsNotNone(fp.profile_for(LIVE_FW))
        for near in (LIVE_FW.lower(), LIVE_FW[:-1], LIVE_FW + " ",
                     "V200R010", "V200R010C00SPC600xx", "", None):
            with self.subTest(near=near):
                self.assertIsNone(fp.profile_for(near))

    def test_unknown_firmware_self_check_refuses_without_fallback(self):
        result = fp.self_check("NOT-PROFILED", VRP5_TRAP_ALL)
        self.assertEqual(fp.NOT_TESTED, result["evidence_level"])
        self.assertEqual("firmware_not_profiled", result["reason"])
        self.assertEqual([], result["expected_names"])
        self.assertFalse(result["link_feature_ready"])

    def test_backup_only_self_check_explains_empty_missing(self):
        result = fp.self_check(BACKUP_FW, VRP5_TRAP_ALL)
        self.assertEqual(fp.BACKUP_ONLY, result["evidence_level"])
        self.assertEqual([], result["missing"])
        self.assertEqual("firmware_not_live_probed", result["reason"])
        self.assertFalse(result["link_feature_ready"])


class SelfCheckTests(unittest.TestCase):
    def test_vrp5_current_column_decides(self):
        result = fp.self_check(LIVE_FW, VRP5_TRAP_ALL)
        self.assertEqual(["linkDown", "linkUp"], result["expected_names"])
        self.assertEqual("on", result["observed"]["linkUp"]["current"])
        self.assertEqual("off", result["observed"]["linkUp"]["default"])
        self.assertTrue(result["all_current_on"])
        self.assertTrue(result["link_feature_ready"])

    def test_off_column_means_not_ready(self):
        text = VRP5_TRAP_ALL.replace("off                     on", "off                     off")
        result = fp.self_check(LIVE_FW, text)
        self.assertFalse(result["all_current_on"])
        self.assertFalse(result["link_feature_ready"])

    def test_missing_row_is_reported(self):
        text = "\n".join(ln for ln in VRP5_TRAP_ALL.splitlines()
                         if not ln.startswith("linkUp"))
        result = fp.self_check(LIVE_FW, text)
        self.assertEqual(["linkUp"], result["missing"])
        self.assertFalse(result["link_feature_ready"])

    def test_yunshan_lowercase_names_are_found(self):
        profile = fp.profile_for(YUNSHAN_FW)
        self.assertEqual(("linkdown", "linkup"), profile.link_trap_names())
        text = "Feature name: IFNET\nlinkdown   off   on\nlinkup   off   on\n"
        result = profile.self_check(text)
        self.assertEqual([], result["missing"])
        self.assertFalse(result["case_mismatch"])
        self.assertTrue(result["link_feature_ready"])

    def test_case_mismatch_is_flagged_not_hidden(self):
        # 用 R010 的字典（CamelCase）去读一份小写回显：能查到，但必须报出来。
        text = "Feature name: IFNET\nlinkdown   off   on\nlinkup   off   on\n"
        result = fp.self_check(LIVE_FW, text)
        self.assertEqual([], result["missing"])
        self.assertTrue(result["case_mismatch"])
        self.assertEqual("linkdown", result["observed"]["linkDown"]["matched_as"])

    def test_self_check_scope_is_not_an_outbound_verdict(self):
        result = fp.self_check(LIVE_FW, VRP5_TRAP_ALL)
        self.assertIn("NOT an outbound-readiness verdict", result["scope"])


class NoExpansionTests(unittest.TestCase):
    """字典是参考数据，不是下发能力。这组用例防止它被当成第二个指令包。"""

    def test_registry_still_has_only_trap_target(self):
        self.assertEqual(["trap-target"], sorted(cp.PACKS))
        self.assertEqual(frozenset({R024_FW}), cp.TRAP_TESTED_FIRMWARES)

    def test_hardcoded_link_features_only_match_two_firmwares(self):
        # 这正是「按固件代际查表」的理由：硬编码在 11/13 种固件上查不到。
        with_product = fp.coverage()["firmwares_with_product_link_features"]
        self.assertEqual(["V200R021C10SPC600", "V200R024C00SPC500"], with_product)
        for fw, profile in fp.all_profiles().items():
            if profile.evidence_level != fp.LIVE_PROBE:
                continue
            with self.subTest(fw=fw):
                self.assertEqual(fw in with_product,
                                 bool(profile.product_link_features["present"]))
                # `link_trap_names()` 是 IFNET 段的 `linkUp/linkDown`，
                # 与 `cp.LINK_FEATURES`（FMRuMngRu*）**永不重合**——
                # 这正是「按名字硬编码会让 76/77 台判 missing」的结构性原因。
                self.assertFalse(set(profile.link_trap_names()) & set(cp.LINK_FEATURES))
                if fw in with_product:
                    self.assertEqual(sorted(cp.LINK_FEATURES),
                                     profile.product_link_features["names"])

    def test_every_draft_is_non_executable(self):
        for fw, profile in fp.all_profiles().items():
            with self.subTest(fw=fw):
                draft = profile.drafts()
                self.assertFalse(draft["executable"])
                self.assertTrue(draft["verification_pending"])
                self.assertEqual(fw, draft["firmware"])
                self.assertTrue(draft["commands"])

    def test_undo_target_host_is_truncated(self):
        # V7 §21.6.5：照抄正向命令去撤销会失败。
        for fw, profile in fp.all_profiles().items():
            with self.subTest(fw=fw):
                commands = profile.drafts()["commands"]
                self.assertIn("v3 privacy", commands["target_host"])
                self.assertNotIn("v3 privacy", commands["undo_target_host"])
                self.assertIn("securityname <USER>", commands["undo_target_host"])

    def test_undo_global_switch_is_positive_resend_not_undo(self):
        # `.27` 的 `undo ... feature-name IFNET` 留下不可再撤的残留行。
        for fw, profile in fp.all_profiles().items():
            with self.subTest(fw=fw):
                self.assertEqual(
                    "snmp-agent trap disable",
                    profile.drafts()["commands"]["undo_global_trap_enable"])
                self.assertTrue(any("正向下发" in note for note in profile.notes))

    def test_verified_writes_only_on_two_historically_tested_firmwares(self):
        self.assertEqual(
            {LIVE_FW, R024_FW},
            {fw for fw, p in fp.all_profiles().items() if p.verified_writes})

    def test_backup_only_notes_admit_inference(self):
        profile = fp.profile_for(BACKUP_FW)
        self.assertTrue(any("未经该固件真机验证" in n for n in profile.notes))
        self.assertEqual(fp.BACKUP_ONLY, profile.evidence_level)


if __name__ == "__main__":
    unittest.main()
