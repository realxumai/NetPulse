"""P2 隔离 VLAN：离线解析、五态、指令包与下发解耦（不连设备）。"""

import unittest
from datetime import datetime

from netpulse import config_pack as cp
from netpulse import config_push
from netpulse import isolate_check
from netpulse import isolate_vlan as iv
from netpulse import switch_capability as sc

NOW = datetime(2026, 11, 19, 12, 0, 0)
BASE = """#\nsysname sw\n#\nvlan batch 321 3500 to 3502\n#\ninterface GigabitEthernet0/0/1\n port link-type access\n port default vlan 321\n#\nreturn\n"""


class IsolateVlanParseTests(unittest.TestCase):
    def test_vlan_batch_forms_and_ranges(self):
        text = "vlan batch 3500\nvlan batch 3501 3502\nvlan batch 3503 to 3505\n"
        self.assertEqual(iv.parse_vlan_batch(text), {3500, 3501, 3502, 3503, 3504, 3505})

    def test_substring_and_undo_are_not_matches(self):
        text = "vlan batch 35000\nundo vlan batch 3500\n#\ninterface Vlanif177\n ip address 192.127.177.251 255.255.255.0\n"
        self.assertNotIn(3500, iv.parse_vlan_batch(text))
        self.assertEqual(iv.svi_interfaces(iv.interface_blocks(text), 177), ["Vlanif177"])

    def test_interface_block_and_carrier(self):
        text = BASE + "interface GigabitEthernet0/0/48\n port link-type trunk\n port trunk allow-pass vlan 3500\n"
        blocks = iv.interface_blocks(text)
        self.assertEqual(iv.carrying_interfaces(blocks, 3500), ["GigabitEthernet0/0/48"])
        self.assertEqual(iv.evaluate_config(text)["state"], "partial")

    def test_hybrid_and_all_are_carriers(self):
        text = ("vlan batch 3500\ninterface GigabitEthernet0/0/2\n"
                " port link-type hybrid\n port hybrid tagged vlan 3000 to 3510\n"
                "interface GigabitEthernet0/0/3\n port link-type hybrid\n"
                " port hybrid untagged vlan all\n")
        carriers = iv.carrying_interfaces(iv.interface_blocks(text), 3500)
        self.assertEqual(carriers, ["GigabitEthernet0/0/2", "GigabitEthernet0/0/3"])

    def test_present_and_usable_is_ok(self):
        parsed = iv.evaluate_config(BASE)
        self.assertEqual(parsed["state"], "ok")
        self.assertTrue(parsed["present"])
        self.assertEqual(parsed["svi_lines"], [])
        self.assertEqual(parsed["carried_by"], [])

    def test_svi_makes_partial(self):
        text = BASE + "interface Vlanif3500\n ip address 10.0.0.1 255.255.255.0\n"
        parsed = iv.evaluate_config(text)
        self.assertEqual(parsed["state"], "partial")
        self.assertEqual(parsed["svi_lines"], ["Vlanif3500"])


class IsolateCapabilityTests(unittest.TestCase):
    def test_offline_states(self):
        self.assertEqual(sc.isolate_capability(BASE).state, sc.OK)
        self.assertEqual(sc.isolate_capability("vlan batch 321\n").state, sc.NONE)
        partial = BASE + "interface Vlanif3500\n ip address 10.0.0.1 255.255.255.0\n"
        self.assertEqual(sc.isolate_capability(partial).state, sc.PARTIAL)
        self.assertEqual(sc.isolate_capability(None).state, sc.NO_BACKUP)

    def test_absent_live_is_none(self):
        cap = sc.isolate_capability("vlan batch 321\n",
                                    live={"kind": "absent", "checked_at": NOW})
        self.assertEqual(cap.state, sc.NONE)

    def test_timeout_keeps_unknown_and_previous_state(self):
        cap = sc.isolate_capability(BASE, live={"kind": "timeout",
                                                "error": "超时", "checked_at": NOW})
        self.assertEqual(cap.state, sc.UNKNOWN)
        self.assertEqual(cap.detail["previous_state"], sc.OK)
        self.assertEqual(cap.detail["source"], "backup")
        self.assertEqual(cap.summary, "无法核对")

    def test_live_present_without_backup_is_unknown(self):
        cap = sc.isolate_capability(None,
                                    live={"kind": "present", "name": "", "checked_at": NOW})
        self.assertEqual(cap.state, sc.UNKNOWN)
        self.assertIn("缺少配置备份", cap.detail["check_error"])

    def test_live_present_and_backup_present_uses_backup_usability(self):
        cap = sc.isolate_capability(BASE,
                                    live={"kind": "present", "name": "", "checked_at": NOW})
        self.assertEqual(cap.state, sc.OK)
        self.assertEqual(cap.detail["source"], "backup+live")
        self.assertIn(3500, cap.detail["vlans"])

    def test_live_present_but_backup_absent_is_unknown(self):
        cap = sc.isolate_capability("vlan batch 321\n",
                                    live={"kind": "present", "name": "", "checked_at": NOW})
        self.assertEqual(cap.state, sc.UNKNOWN)
        self.assertIn("配置备份", cap.detail["check_error"])

    def test_live_absent_but_backup_present_is_none_with_conflict(self):
        cap = sc.isolate_capability(BASE,
                                    live={"kind": "absent", "checked_at": NOW})
        self.assertEqual(cap.state, sc.NONE)
        self.assertIn("备份可能已过期", cap.detail["check_error"])


class IsolatePackTests(unittest.TestCase):
    def facts(self, text, firmware="V200R010C00SPC600"):
        return cp.DeviceFacts(
            switch_id=1, name="sw", ip_address="192.0.2.1", vendor="huawei",
            firmware=firmware, engine_id_db=None, config_text=text,
            trap_all_text="", live_engine_id=None)

    def test_pack_flags_do_not_require_user_or_trap_facts(self):
        pack = cp.get_pack("isolate-vlan")
        self.assertFalse(pack.needs_target_address)
        self.assertFalse(pack.needs_user)
        self.assertFalse(pack.needs_trap_facts)
        self.assertIn("V200R010C00SPC600", pack.tested_firmwares)
        # 2026-11-20 `.27` 真机跑通创建/读回/撤除并回基线后入册。
        self.assertIn("V200R024C00SPC500", pack.tested_firmwares)
        self.assertNotIn("V200R011C10SPC600", pack.tested_firmwares)

    def test_missing_vlan_plans_create(self):
        plan = cp.get_pack("isolate-vlan").plan(self.facts("vlan batch 321\n"))
        self.assertTrue(plan.prereq.ok)
        self.assertEqual(plan.commands, ("vlan batch 3500",))
        self.assertEqual(plan.undo_commands, ("undo vlan batch 3500",))
        self.assertIsNone(plan.noop_reason)

    def test_present_usable_is_noop(self):
        plan = cp.get_pack("isolate-vlan").plan(self.facts(BASE))
        self.assertTrue(plan.prereq.ok)
        self.assertEqual(plan.noop_reason, "vlan_present")
        self.assertEqual(plan.commands, ())

    def test_partial_is_refused_not_noop(self):
        text = BASE + "interface Vlanif3500\n ip address 10.0.0.1 255.255.255.0\n"
        plan = cp.get_pack("isolate-vlan").plan(self.facts(text))
        self.assertFalse(plan.prereq.ok)
        self.assertEqual(plan.prereq.code, "vlan_in_use")
        self.assertIsNone(plan.noop_reason)

    def test_firmware_gate(self):
        plan = cp.get_pack("isolate-vlan").plan(
            self.facts("vlan batch 321\n", firmware="V200R011C10SPC600"))
        self.assertFalse(plan.prereq.ok)
        self.assertEqual(plan.prereq.code, cp.FIRMWARE_NOT_TESTED)

    def test_normalize_inputs_skips_user_for_isolate(self):
        pack = cp.get_pack("isolate-vlan")
        ticket, ids, address, user = config_push._normalize_inputs(
            "T-1", [1], "", "", pack=pack)
        self.assertEqual((ticket, ids, address, user), ("T-1", [1], "", ""))

    def test_trap_pack_still_requires_user(self):
        from netpulse.errors import ApiError
        with self.assertRaises(ApiError):
            config_push._normalize_inputs(
                "T-1", [1], "", "", pack=cp.get_pack("snmp-link-trap"))


class ParseVlanDisplayTests(unittest.TestCase):
    """`.26` 的真实回显：不存在的 VLAN 必须判 absent，存在判 present。"""

    ABSENT = "Error: The VLAN does not exist.\n"
    PRESENT = (
        "--------------------------------------------------------------------------------\n"
        "VID  Type    Ports                                                          \n"
        "--------------------------------------------------------------------------------\n"
        "300  common  TG:GE0/0/8(U)      GE0/0/52(U)                                     \n"
        "\n"
        "VID  Status  Property      MAC-LRN Statistics Description      \n"
        "--------------------------------------------------------------------------------\n"
        "300  enable  default       enable  disable    VLAN 0300                         \n"
    )

    def test_absent_comes_from_device_message(self):
        got = isolate_check.parse_vlan_display(self.ABSENT, 3500)
        self.assertEqual(got["kind"], "absent")

    def test_present_requires_exact_vid_column(self):
        got = isolate_check.parse_vlan_display(self.PRESENT, 300)
        self.assertEqual(got["kind"], "present")
        self.assertIn("common", got["line"])

    def test_prefix_vid_is_not_a_match(self):
        # `VLAN 0300` 是描述列，不算；`3000` 也不能命中 300。
        text = (self.PRESENT.replace("300  common", "3000 common")
                .replace("300  enable", "3000 enable"))
        self.assertEqual(isolate_check.parse_vlan_display(text, 300)["kind"],
                         "unrecognized")

    def test_garbage_is_unknown_not_absent(self):
        got = isolate_check.parse_vlan_display("Permission denied\n", 3500)
        self.assertEqual(got["kind"], "unrecognized")
        self.assertTrue(got["error"])


if __name__ == "__main__":
    unittest.main()
