"""钉住固件命令字典的三件事：证据分级、精确匹配、以及「草案恒不可执行」。

## 用例来自 2026-11-07 的只读普查（不是拍脑袋写的形状）

- 13 种固件 / 77 台；**13 种全部真机只读实测**（`backup_only` 归零）。
  前两轮判「全网段不可达」的 R019C10/R020C10 实为 `conn_timeout` 过短导致的假失联。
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
from dataclasses import replace
from pathlib import Path
from unittest import mock

from netpulse import config_pack as cp
from netpulse import firmware_profiles as fp

LIVE_FW = "V200R010C00SPC600"       # `.26`，单变量实验那台
YUNSHAN_FW = "V600R023C00SPC500"    # 小写 linkup/linkdown
R024_FW = "V200R024C00SPC500"       # pack-1 白名单：`.27` 试点闭环
OLD_VRP_FW = "V100R006C05"          # pack-1 白名单：241.21，三段证据齐于 2026-11-10
SLOW_FW = "V200R019C10SPC500"       # 建链 17.66s，`conn_timeout=10/12` 会假失联
SLOW_FW_2 = "V200R020C10SPC500"     # 建链 14.73s，同上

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

    def test_evidence_levels_are_all_13_live(self):
        """11/2 → 13/0：TCP 22 全通但建链慢，超时改 30s 后两台都读到了回显。"""
        summary = fp.coverage()
        self.assertEqual({"live_probe": 13, "backup_only": 0, "not_tested": 0},
                         summary["by_evidence"])
        self.assertEqual(77, summary["device_count"])
        self.assertEqual([], summary["backup_only_firmwares"])
        self.assertIn(SLOW_FW, summary["live_firmwares"])
        self.assertIn(SLOW_FW_2, summary["live_firmwares"])
        self.assertEqual([SLOW_FW, SLOW_FW_2], summary["slow_login_firmwares"])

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

    def test_live_profiles_have_link_names_unprobed_ones_do_not(self):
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

    def test_non_live_self_check_explains_empty_missing(self):
        """13/13 全实测后字典里没有 backup_only 了，但这条分支仍要钉住：
        `missing=[]` 的语义是「没查」，不是「全找到了」。用合成 profile 测。
        """
        profile = replace(fp.profile_for(SLOW_FW), evidence_level=fp.BACKUP_ONLY)
        result = profile.self_check(VRP5_TRAP_ALL)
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
        # 2026-11-07 B 拍板后注册表为两个包；字典仍然只是参考数据，
        # **字典里的写命令草案不因为注册而自动变成可下发**——
        # `snmp-link-trap` 的命令只从实测形态出，且必须过 risk_confirmed 闸门。
        # 2026-11-19：`isolate-vlan`（只建 VLAN 表项）是第三个包，与字典无关。
        self.assertEqual(["isolate-vlan", "snmp-link-trap", "trap-target"],
                         sorted(cp.PACKS))
        # pack-1 白名单 = 该包自己跑通过「下发 → 读回 → 撤销/恢复」的固件串。
        # 2026-11-10 起两条：`.27`（R024）与 241.21（`V100R006C05`，3 台）。
        # **新增必须先在真机补齐三段**，不是改常量就能加。
        self.assertEqual(frozenset({R024_FW, OLD_VRP_FW}), cp.TRAP_TESTED_FIRMWARES)

    def test_every_profile_has_a_registered_undo_shape(self):
        """§30.28：撤销骨架按代际分叉，13 个固件的草案必须都能被严格枚举识别。"""
        for fw, profile in fp.all_profiles().items():
            with self.subTest(fw=fw):
                self.assertIn(profile.undo_target_host_shape(),
                              (fp.UNDO_SHAPE_SHORT, fp.UNDO_SHAPE_LONG))
        self.assertEqual(fp.undo_target_host_shape_for(OLD_VRP_FW),
                         fp.UNDO_SHAPE_SHORT)
        self.assertEqual(fp.undo_target_host_shape_for(R024_FW),
                         fp.UNDO_SHAPE_LONG)
        self.assertIsNone(fp.undo_target_host_shape_for("V9-UNKNOWN"))
        self.assertIsNone(fp.undo_target_host_shape_for(None))

    def test_hardcoded_link_features_only_match_two_firmwares(self):
        # 这正是「按固件代际查表」的理由：13 种里 11 种查不到这两个名字。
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

    def test_blocking_hazards_travel_with_every_draft(self):
        """拿到命令草案的人必须同时看到「撤销留残留」与「`?` 会真下发」。"""
        for fw, profile in fp.all_profiles().items():
            with self.subTest(fw=fw):
                draft = profile.drafts()
                self.assertEqual(
                    {"undo_feature_switch_leaves_residue", "help_probe_can_execute"},
                    set(draft["blocking_hazards"]))
                self.assertEqual(4, len(draft["hazards"]))
                self.assertTrue(all(h["evidence"] and h["conclusion"]
                                    for h in draft["hazards"]))

    def test_undo_global_switch_is_positive_resend_not_undo(self):
        # `.27` 的 `undo ... feature-name IFNET` 留下不可再撤的残留行。
        for fw, profile in fp.all_profiles().items():
            with self.subTest(fw=fw):
                self.assertEqual(
                    "snmp-agent trap disable",
                    profile.drafts()["commands"]["undo_global_trap_enable"])
                self.assertTrue(any("正向下发" in note for note in profile.notes))

    def test_verified_writes_only_on_three_historically_tested_firmwares(self):
        """`verified_writes` 是**历史实跑记录**，不是「按同代推断」。

        2026-11-10 起三条：`.26`（单变量实验）、`.27`（pack-1 试点）、
        241.21（`V100R006C05`：target-host 正向 + 撤销都在真机跑通）。
        """
        self.assertEqual(
            {LIVE_FW, R024_FW, OLD_VRP_FW},
            {fw for fw, p in fp.all_profiles().items() if p.verified_writes})

    def test_no_profile_claims_backup_only_inference(self):
        """13 种都有真机证据 ⇒ 不许再出现「按同代推断、禁止下发」的免责声明。"""
        for fw, profile in fp.all_profiles().items():
            with self.subTest(fw=fw):
                self.assertEqual(fp.LIVE_PROBE, profile.evidence_level)
                self.assertFalse(any("未经该固件真机验证" in n for n in profile.notes))


class ConnectionTests(unittest.TestCase):
    """建链耗时是「命令下发」的前置参数，必须能按固件查到，不许外推。"""

    def test_slow_firmwares_need_30_seconds(self):
        for fw in (SLOW_FW, SLOW_FW_2):
            with self.subTest(fw=fw):
                profile = fp.profile_for(fw)
                self.assertEqual(30, fp.min_conn_timeout_for(fw))
                self.assertGreaterEqual(profile.connection["observed_login_seconds"], 14)
                self.assertIn("假失联", profile.connection["note"])

    def test_unmeasured_is_none_not_product_default(self):
        """没测过 ≠ 产品默认 15s 够用；`None` 要求调用方显式决定。"""
        self.assertIsNone(fp.min_conn_timeout_for(LIVE_FW))
        self.assertEqual("not_measured", fp.profile_for(LIVE_FW).connection["source"])
        self.assertIsNone(fp.min_conn_timeout_for("NOT-PROFILED"))

    def test_policy_is_in_the_data_file(self):
        raw = json.loads(fp.DATA_FILE.read_text(encoding="utf-8"))
        self.assertIn("conn_timeout=15", raw["connection_policy"])
        self.assertIn("probe-slow.json", raw["sources"])


if __name__ == "__main__":
    unittest.main()
