"""`config_pack` 的纯函数判据（不连设备、不碰库）。

这些用例守的是四轮实验换来的那条纪律：**查「对象在不在」不算查实**。
所以每条拒绝码都要有一个「把参数拿掉就变红」的用例，并且 `refused` 必须带指路文案。
"""

import unittest
from unittest import mock

from netpulse import config_pack as cp
from netpulse import firmware_profiles as fp


CONFIG_OK = """#
sysname test
#
snmp-agent local-engineid 8000DDED033CC786DE2240
snmp-agent sys-info version v3
snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview
snmp-agent mib-view included HWview internet
snmp-agent mib-view included HWview lldpRemEntry
snmp-agent usm-user v3 u1
snmp-agent usm-user v3 u1 group nms01
snmp-agent usm-user v3 u1 authentication-mode sha cipher xxx
snmp-agent usm-user v3 u1 privacy-mode aes128 cipher xxx
#
return
"""

TRAP_ALL_OK = """------------------------------------------------------------------------------
Feature name: RUMNG
Trap number : 34
------------------------------------------------------------------------------
Trap name                       Default switch status   Current switch status
FMRuMngRuLinkAbnormal           on                      on
FMRuMngRuPortLinkDown           on                      on
FMRuMngRuPortLinkUp             on                      on
FMRuMngRuPortCrcErrorRising     on                      on

Feature name: IFNET
Trap number : 2
------------------------------------------------------------------------------
Trap name                       Default switch status   Current switch status
linkDown                        off                     on
linkUp                          off                     on
"""

TARGET_LINE = ("snmp-agent target-host trap address udp-domain 192.127.32.11 "
               "params securityname u1 v3 privacy")


def facts(**overrides):
    base = dict(
        switch_id=3172,
        name="test",
        ip_address="192.127.241.27",
        vendor="huawei",
        firmware="V200R024C00SPC500",
        engine_id_db="8000DDED033CC786DE2240",
        config_text=CONFIG_OK,
        trap_all_text=TRAP_ALL_OK,
        live_engine_id="SNMP local EngineID: 8000DDED033CC786DE2240",
    )
    base.update(overrides)
    return cp.DeviceFacts(**base)


class RegistryTests(unittest.TestCase):
    def test_only_trap_is_registered_this_phase(self):
        # 2026-11-07 B 拍板：第二个包 `snmp-link-trap` 注册（例外通道 =
        # 逐台票据 + risk_confirmed，见 test_config_pack_link_trap）。
        # 2026-11-19 P2：第三个包 `isolate-vlan` 注册，写证据在 `.26`
        # V200R010C00SPC600（只建 VLAN，不碰端口）。**注册表仍不许私自扩容**——
        # 再加包必须先有对应真机写证据与拍板记录。
        self.assertEqual(set(cp.PACKS), {"trap-target", "snmp-link-trap", "isolate-vlan"})
        self.assertEqual(cp.TRAP_TARGET.form, "trap")
        self.assertIs(cp.get_pack("snmp-link-trap").requires_risk_confirmation, True)
        isolate = cp.get_pack("isolate-vlan")
        self.assertFalse(isolate.needs_user)
        self.assertFalse(isolate.needs_trap_facts)
        # 2026-11-20 `.27` 补了本包的创建/撤除/回基线证据（不碰端口）。
        self.assertEqual(isolate.tested_firmwares,
                         {"V200R010C00SPC600", "V200R024C00SPC500"})

    def test_firmware_is_exact_match(self):
        pack = cp.TRAP_TARGET
        self.assertIn("V200R024C00SPC500", pack.tested_firmwares)
        # 历史记录里的 R022 是换机前的同一台；抄它会把唯一能测的台判 refused。
        self.assertNotIn("V200R022C00SPC500", pack.tested_firmwares)

        old = facts(firmware="V200R022C00SPC500")
        result = pack.prerequisites(old, address="192.127.32.11", user="u1")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.FIRMWARE_NOT_TESTED)

    def test_r010_trap_target_is_registered_after_live_cycle(self):
        pack = cp.TRAP_TARGET
        self.assertIn("V200R010C00SPC600", pack.tested_firmwares)
        result = pack.prerequisites(
            facts(firmware="V200R010C00SPC600"),
            address="192.127.32.11", user="u1")
        self.assertTrue(result.ok, result)
        self.assertNotEqual(result.code, cp.FIRMWARE_NOT_TESTED)

    def test_every_rejection_has_guidance(self):
        codes = [value for name, value in vars(cp).items()
                 if name.isupper() and isinstance(value, str) and value.endswith("_")
                 or name.isupper() and isinstance(value, str) and "_" in value]
        for code in set(codes):
            if code in (cp.TRAP_FORM, cp.TRAP_TARGET_ID):
                continue
            self.assertTrue(cp.guidance(code), f"{code} 没有指路文案")


class PrerequisiteTests(unittest.TestCase):
    def setUp(self):
        self.pack = cp.TRAP_TARGET
        self.address = "192.127.32.11"
        self.user = "u1"

    def check(self, **overrides):
        return self.pack.prerequisites(facts(**overrides), address=self.address, user=self.user)

    def test_happy_path_planned(self):
        result = self.check()
        self.assertTrue(result.ok, result)
        self.assertFalse(result.target_present)
        self.assertEqual(result.detail["group"], "nms01")
        self.assertEqual(result.detail["view"], "HWview")

    def test_target_present_is_noop_signal(self):
        result = self.check(config_text=CONFIG_OK + TARGET_LINE + "\n")
        self.assertTrue(result.ok)
        self.assertTrue(result.target_present)

    def test_missing_notify_view_is_refused(self):
        broken = CONFIG_OK.replace(
            "snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview",
            "snmp-agent group v3 nms01 privacy read-view HWview")
        result = self.check(config_text=broken)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.MISSING_NOTIFY_VIEW)
        self.assertIn("group_line", result.detail)

    def test_view_not_covering_trap_is_refused(self):
        broken = CONFIG_OK.replace(
            "snmp-agent mib-view included HWview internet",
            "snmp-agent mib-view included HWview lldpRemEntry")
        result = self.check(config_text=broken)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.VIEW_NOT_COVERING_TRAP)
        self.assertEqual(result.detail["view"], "HWview")

    def test_feature_current_off_is_refused(self):
        # 2026-11-07 B 落地：feature 判据按固件字典（IFNET linkUp/linkDown），
        # 不再硬编码 RUMNG 的 FMRuMngRuPortLink*（§21.6.10）。
        broken = TRAP_ALL_OK.replace(
            "linkUp                          off                     on",
            "linkUp                          off                     off")
        result = self.check(trap_all_text=broken)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.MISSING_FEATURE_TRAP_SWITCH)
        self.assertIn("linkUp", result.detail)

    def test_feature_row_missing_is_refused(self):
        broken = TRAP_ALL_OK.replace("linkDown                        off                     on", "")
        result = self.check(trap_all_text=broken)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.MISSING_FEATURE_TRAP_SWITCH)

    def test_sys_info_without_v3_is_refused(self):
        broken = CONFIG_OK.replace("snmp-agent sys-info version v3",
                                   "snmp-agent sys-info version v2c")
        result = self.check(config_text=broken)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.SYS_INFO_NO_V3)

    def test_usm_user_missing_is_refused(self):
        broken = "\n".join(line for line in CONFIG_OK.splitlines()
                           if not line.startswith("snmp-agent usm-user v3 u1"))
        result = self.check(config_text=broken)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.USM_USER_MISSING)

    def test_usm_user_without_group_is_refused(self):
        broken = CONFIG_OK.replace("snmp-agent usm-user v3 u1 group nms01\n", "")
        result = self.check(config_text=broken)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.USM_USER_NOT_IN_GROUP)

    def test_missing_engine_id_is_refused(self):
        result = self.check(engine_id_db=None)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.MISSING_ENGINE_ID)

    def test_engine_id_mismatch_is_refused(self):
        result = self.check(engine_id_db="8000DDED033CC786D87450")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.ENGINE_ID_MISMATCH)
        self.assertIn("engine_id_live", result.detail)

    def test_unreadable_live_engine_id_is_refused(self):
        result = self.check(live_engine_id="not an engine id")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.ENGINE_ID_UNREADABLE)

    def test_existing_target_with_wrong_level_is_conflict_not_noop(self):
        wrong = CONFIG_OK + TARGET_LINE.replace("v3 privacy", "v3 auth") + "\n"
        result = self.check(config_text=wrong)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.TARGET_CONFLICT)

    def test_existing_inform_target_is_conflict_for_trap_pack(self):
        # 已有 inform 目标时再叠加 trap 会变成两个去向；宁可 refused 让人确认。
        inform = "snmp-agent target-host inform address udp-domain 192.127.32.11 " \
                 "params securityname u1 v3 privacy"
        result = self.check(config_text=CONFIG_OK + inform + "\n")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.TARGET_CONFLICT)
        self.assertEqual(result.detail["form"], "inform")

    def test_non_huawei_is_refused(self):
        result = self.check(vendor="cisco")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.UNSUPPORTED_VENDOR)


class CommandTests(unittest.TestCase):
    def test_forward_command_is_exact(self):
        self.assertEqual(cp.TRAP_TARGET.commands("192.127.32.11", "u1"), [
            "snmp-agent target-host trap address udp-domain 192.127.32.11 "
            "params securityname u1 v3 privacy"
        ])

    def test_r024_undo_is_truncated_at_username(self):
        line = cp.TRAP_TARGET.undo_commands(
            "192.127.32.11", "u1", "V200R024C00SPC500")[0]
        self.assertEqual(
            line,
            "undo snmp-agent target-host trap address udp-domain 192.127.32.11 "
            "params securityname u1")
        # 照抄正向的版本/级别会 Too many parameters（§21.6.5 实测）。
        self.assertNotIn("v3", line)
        self.assertNotIn("privacy", line)

    def test_r010_undo_uses_the_long_shape(self):
        lines = cp.TRAP_TARGET.undo_commands(
            "192.127.32.20", "u1", "V200R010C00SPC600")
        self.assertEqual(lines, [
            "undo snmp-agent target-host trap address udp-domain 192.127.32.20 "
            "params securityname u1"])

    def test_old_vrp_undo_uses_the_short_shape(self):
        """§30.28：老 VRP 的 `target-host` 后**直接吃 IP**，长形态已被六试否证。"""
        lines = cp.TRAP_TARGET.undo_commands(
            "192.127.32.11", "u1", "V100R006C05")
        self.assertEqual(lines, [
            "undo snmp-agent target-host 192.127.32.11 securityname u1"])
        for forbidden in ("udp-domain", "params", "v3", "privacy"):
            self.assertNotIn(forbidden, lines[0])

    def test_unregistered_firmware_gets_no_undo_reference(self):
        """宁缺勿滥：不带固件 / 固件未建档，都不给可能被设备拒绝的撤销参考。"""
        self.assertEqual(cp.TRAP_TARGET.undo_commands(
            "192.127.32.11", "u1"), [])
        self.assertEqual(cp.TRAP_TARGET.undo_commands(
            "192.127.32.11", "u1", "V9-UNKNOWN"), [])

    def test_plan_marks_the_gap_when_undo_shape_is_unknown(self):
        """豁免固件闸但字典没登记形态：撤销给空 + detail 标记，不静默。"""
        dev = facts()
        with mock.patch.object(fp, "undo_target_host_shape_for",
                               return_value=None):
            plan = cp.TRAP_TARGET.plan(dev, address="192.127.32.11", user="u1",
                                       skip_firmware_gate=True)
        self.assertTrue(plan.prereq.ok)
        self.assertTrue(plan.commands)
        self.assertEqual(list(plan.undo_commands), [])
        self.assertTrue(plan.prereq.detail.get("undo_shape_unknown"))
        self.assertEqual(plan.prereq.detail.get("firmware"), dev.firmware)

    def test_target_values_cannot_inject_commands(self):
        for address, user in (
            ("192.127.32.11 params securityname u1", "u1"),
            ("192.127.32.11", "u1 v3 privacy"),
            ("192.127.32.11", "u1\nshutdown"),
            ("192.127.32.11", "u1;reload"),
            ("192.127.32.11", ""),
            ("not-an-ip", "u1"),
            ("2001:db8::1", "u1"),
        ):
            with self.assertRaises(ValueError):
                cp.commands(address, user)

    def test_unknown_form_is_rejected(self):
        with self.assertRaises(ValueError):
            cp.commands("192.127.32.11", "u1", form="inform")


class ReadbackTests(unittest.TestCase):
    BLOCK = """Target-host NO. 1
-----------------------------------------------------------
  IP-address    : 192.127.32.11
  Domain        : -
  Source interface : -
  VPN instance  : -
  Security name : u1
  Port          : 162
  Type          : trap
  Version       : v3
  Level         : Privacy
  NMS type      : NMS
  With ext-vb   : No
-----------------------------------------------------------
"""

    def test_matching_block_passes(self):
        ok, detail = cp.TRAP_TARGET.readback_verdict(
            self.BLOCK, address="192.127.32.11", user="u1")
        self.assertTrue(ok, detail)
        self.assertEqual(detail["matched"]["port"], "162")

    def test_wrong_level_fails(self):
        broken = self.BLOCK.replace("Level         : Privacy", "Level         : Auth")
        ok, detail = cp.TRAP_TARGET.readback_verdict(
            broken, address="192.127.32.11", user="u1")
        self.assertFalse(ok)
        self.assertEqual(detail["reason"], "fields_mismatch")

    def test_empty_or_truncated_readback_fails(self):
        for text in ("", "Target-host NO. 1\n  IP-address : 192.127.32.11\n"):
            ok, detail = cp.TRAP_TARGET.readback_verdict(
                text, address="192.127.32.11", user="u1")
            self.assertFalse(ok)
            self.assertIn(detail["reason"], ("empty_readback", "fields_mismatch", "short_readback"))


if __name__ == "__main__":
    unittest.main()
