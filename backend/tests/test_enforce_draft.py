"""写命令草稿与解除判定。用 10-14 的回显，不连接设备。"""

import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from netpulse.enforce_draft import (
    TESTED_FIRMWARES,
    decide_release,
    draft_block,
    draft_shutdown,
    judge_shutdown_feedback,
)
from netpulse.snapshots import snapshot_from_cli

ROOT = Path(__file__).resolve().parents[2] / "test" / "2026-10-14-write-ops-baseline"
NOW = datetime(2026, 10, 17, 12, 0, 0)
PORT = "GigabitEthernet0/0/2"


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _flat(draft) -> tuple[str, ...]:
    return draft.command_text()


class DraftTests(unittest.TestCase):
    def test_shutdown_matches_the_tested_command_list(self):
        # 取集合里的**每一个**固件分别验一遍：
        # 2026-10-17 之前这里只验了一个单串，于是第二个固件明明也实测通过了
        # 却因为「只认单值」被判成 firmware_not_tested。
        for fw in sorted(TESTED_FIRMWARES):
            with self.subTest(firmware=fw):
                draft = draft_shutdown(PORT, fw)
                self.assertEqual(_flat(draft), (f"interface {PORT}", "shutdown"))
                self.assertFalse(draft.saves)
                self.assertTrue(draft.sendable)
                self.assertNotIn("save", _flat(draft))
                self.assertNotIn("system-view", _flat(draft))
        feedback = judge_shutdown_feedback(_read("t2_shutdown_raw.txt"))
        self.assertTrue(feedback.first_success)
        duplicate = judge_shutdown_feedback(_read("t5_idempotent_raw.txt"))
        self.assertFalse(duplicate.first_success)
        self.assertEqual(duplicate.reason, "ok:duplicate")
        failed = judge_shutdown_feedback(_read("t5_bad_port_GigabitEthernet0_0_99.txt"))
        self.assertFalse(failed.first_success)
        self.assertIn("wrong_parameter", failed.reason)

    def test_the_shipped_shutdown_list_is_the_nine_tested_firmware_strings(self):
        """**清单是集合，不是单值**（2026-10-21 扩充到 8 条，2026-10-27 增到 9 条）。

        每条都有「下发 → 读回 `*down` → `undo shutdown` → 读回 up → **哈希逐字节回基线**」
        的真机留档（`test/2026-10-21-shutdown-whitelist/`；
        `V200R024C00SPC500` 在 `test/2026-10-27-progress-review/`）。**键是精确串**，不做前缀/通配。
        """
        from netpulse.checks import SHUTDOWN_TESTED_FIRMWARES

        self.assertEqual(set(SHUTDOWN_TESTED_FIRMWARES), {
            "V100R006C05",
            "V200R010C00SPC600",
            "V200R019C10SPC500",
            "V200R020C10SPC500",
            "V200R021C00SPC100",
            "V200R021C01SPC200",
            "V200R021C10SPC600",
            "V200R022C00SPC500",
            "V200R024C00SPC500",
        })
        # 测不了的四种：up 的口全挂着真实终端（动了就是真的踢人），或根本不是 VRP
        for firmware in ("V200R008C00SPC500", "V200R011C10SPC600",
                         "V200R019C00SPC500", "V600R023C00SPC500"):
            with self.subTest(firmware=firmware):
                self.assertNotIn(firmware, SHUTDOWN_TESTED_FIRMWARES)
                self.assertFalse(draft_shutdown(PORT, firmware).sendable)

    def test_isolate_vlan_produces_no_command_at_all(self):
        """`draft_block` 没有目标 VLAN，所以 isolate 不能从这里产生命令。

        2026-11-19 恢复 isolate 后，带目标的路径是 `draft_isolate`；
        这个入口只报 `isolate_needs_target`，**绝不降级成 shutdown**，
        也绝不落到 `port-isolate enable`（那是二层隔离组，不涉及 VLAN）。
        """
        draft = draft_block(PORT, "isolate_vlan", sorted(TESTED_FIRMWARES)[0])
        self.assertFalse(draft.sendable)
        self.assertEqual(draft.action, "isolate_vlan")
        self.assertEqual(draft.reason, "isolate_needs_target")
        self.assertEqual(_flat(draft), ())
        self.assertNotIn("port-isolate enable", _flat(draft))
        other = draft_shutdown(PORT, "V600R023C00SPC500")
        self.assertFalse(other.sendable)

    def test_null0_match_releases_without_a_command(self):
        text = _read("port_NULL0.txt")
        snap = snapshot_from_cli(
            text, switch_id=3172, port_ifindex=1, port_name="NULL0",
            port_role="unknown", reason="baseline", now=NOW,
        )
        self.assertIsNone(snap.link_type)
        self.assertIsNone(snap.access_vlan)
        self.assertIsNone(snap.admin_status)
        decision = decide_release(snap, text)
        self.assertTrue(decision.mark_released)
        self.assertEqual(decision.steps, ())

    def test_shutdown_line_asks_for_undo_inside_the_interface(self):
        base = _read("port_GigabitEthernet0_0_2.txt")
        current = base.replace(
            " port default vlan 13\n",
            " port default vlan 13\n shutdown\n",
        )
        snap = snapshot_from_cli(
            base, switch_id=3172, port_ifindex=2, port_name=PORT,
            port_role="user", reason="before_shutdown", now=NOW,
        )
        decision = decide_release(snap, current)
        self.assertFalse(decision.mark_released)
        self.assertEqual(_flat(decision), (f"interface {PORT}", "undo shutdown"))
        self.assertNotIn("save", _flat(decision))
        self.assertTrue(decision.sendable)

    def test_explicit_access_after_default_uses_undo_port_link_type(self):
        snap = snapshot_from_cli(
            "interface GigabitEthernet0/0/10\n#\n",
            switch_id=3172, port_ifindex=10, port_name="GigabitEthernet0/0/10",
            port_role="user", reason="default_access", now=NOW,
        )
        current = "interface GigabitEthernet0/0/10\n port link-type access\n"
        decision = decide_release(snap, current)
        self.assertIn("undo port link-type", _flat(decision))
        self.assertNotIn("port link-type access", _flat(decision))

    def test_allow_pass_undo_is_one_vlan_per_step(self):
        snap = snapshot_from_cli(
            "interface GigabitEthernet0/0/48\n port link-type trunk\n port trunk allow-pass vlan 177 241\n",
            switch_id=3172, port_ifindex=48, port_name="GigabitEthernet0/0/48",
            port_role="uplink", reason="trunk", now=NOW,
        )
        current = (
            "interface GigabitEthernet0/0/48\n port link-type trunk\n"
            " port trunk allow-pass vlan 177 241 321\n"
        )
        decision = decide_release(snap, current)
        self.assertEqual(
            _flat(decision),
            ("interface GigabitEthernet0/0/48", "undo port trunk allow-pass vlan 321"),
        )

    def test_access_vlan_difference_is_not_sendable(self):
        snap = snapshot_from_cli(
            _read("port_GigabitEthernet0_0_2.txt"),
            switch_id=3172, port_ifindex=2, port_name=PORT,
            port_role="user", reason="baseline", now=NOW,
        )
        current = "interface GigabitEthernet0/0/2\n port link-type access\n"
        decision = decide_release(snap, current)
        self.assertIn("access_vlan", decision.untested)
        self.assertFalse(decision.sendable)
        self.assertFalse(decision.mark_released)


class IsolateDraftTests(unittest.TestCase):
    """2026-11-19 P3：隔离命令与解除目标（D3 / D10）。"""

    def test_isolate_draft_only_on_tested_firmware(self):
        from netpulse.enforce_draft import draft_isolate

        ok = draft_isolate(PORT, 3500, "V200R010C00SPC600")
        self.assertTrue(ok.sendable)
        self.assertEqual(ok.command_text(), (f"interface {PORT}", "port default vlan 3500"))
        self.assertFalse(ok.saves)
        # 2026-11-20 `.27` 真机取证后 R024 已入册。
        self.assertTrue(draft_isolate(PORT, 3500, "V200R024C00SPC500").sendable)
        blocked = draft_isolate(PORT, 3500, "V200R019C00SPC500")
        self.assertFalse(blocked.sendable)
        self.assertEqual(blocked.reason, "firmware_not_tested")
        # 不可发送仍可展示「本来要发什么」（与 shutdown 草稿同口径），只是执行器不发。
        self.assertIn("port default vlan 3500", blocked.command_text())

    def test_isolate_bad_target_never_sends(self):
        from netpulse.enforce_draft import draft_isolate

        for target in (None, 0, 4095, "3500", True):
            with self.subTest(target=target):
                draft = draft_isolate(PORT, target, "V200R010C00SPC600")
                self.assertFalse(draft.sendable)
                self.assertEqual(draft.command_text(), ())

    def test_release_restores_authorized_vlan_not_original(self):
        snap = self._snapshot(access_vlan=321)
        current = "interface GigabitEthernet0/0/9\n port link-type access\n port default vlan 3500\n"
        decision = decide_release(snap, current, authorized_vlan=321,
                                  isolate_vlan_id=3500)
        self.assertIn("port default vlan 321", _flat(decision))
        self.assertTrue(decision.sendable)

    def test_release_without_authorized_vlan_needs_manual_choice(self):
        snap = self._snapshot(access_vlan=321)
        current = "interface GigabitEthernet0/0/9\n port link-type access\n port default vlan 3500\n"
        for target in (None, 3500):
            with self.subTest(target=target):
                decision = decide_release(snap, current, authorized_vlan=target,
                                          isolate_vlan_id=3500)
                self.assertIn("access_vlan", decision.untested)
                self.assertFalse(decision.sendable)
                self.assertNotIn("port default vlan", " ".join(_flat(decision)))

    def _snapshot(self, **kw):
        data = dict(port_name=PORT, admin_status="up", link_type="access",
                    access_vlan=13, native_vlan=None, allowed_vlans=None,
                    voice_vlan=None)
        data.update(kw)
        return SimpleNamespace(**data)


class ReleaseDecisionTests(unittest.TestCase):
    """解除阻断的比对判据（计划 3-3）。

    这里的三条都是**实现里真出过的偏差**，不是假想场景：
    阻断路径写出的快照与 `display current-configuration` 的原文，在「未 shutdown」
    这件事上的表示本来就不一样。
    """

    def _snapshot(self, **kw):
        data = dict(port_name=PORT, admin_status="up", link_type="access",
                    access_vlan=13, native_vlan=None, allowed_vlans=None,
                    voice_vlan=None)
        data.update(kw)
        return SimpleNamespace(**data)

    def test_up_snapshot_matches_a_missing_shutdown_line(self):
        """快照里 `admin_status='up'`，设备原文里**根本没有** `shutdown` 这一行。

        2026-10-20 之前按字符串比（`'up' != None`），于是**一致也判不相等**，
        每次解除都只回一份「untested=admin_status」的空草稿——而
        `block_records` 只可能来自阻断路径，也就是这条快照。
        """
        current = f"interface {PORT}\n port link-type access\n port default vlan 13\n"
        decision = decide_release(self._snapshot(), current)
        self.assertTrue(decision.mark_released)
        self.assertEqual(decision.steps, ())
        self.assertEqual(decision.untested, ())

    def test_down_snapshot_matches_the_shutdown_line(self):
        current = (f"interface {PORT}\n shutdown\n port link-type access\n"
                   " port default vlan 13\n")
        decision = decide_release(self._snapshot(admin_status="down"), current)
        self.assertTrue(decision.mark_released)

    def test_still_blocked_port_gets_exactly_one_undo_shutdown(self):
        current = (f"interface {PORT}\n shutdown\n port link-type access\n"
                   " port default vlan 13\n")
        decision = decide_release(self._snapshot(), current)
        self.assertFalse(decision.mark_released)
        self.assertEqual(_flat(decision), (f"interface {PORT}", "undo shutdown"))
        self.assertEqual(decision.untested, ())
        self.assertTrue(decision.sendable)

    def test_equal_pvid_is_not_a_reason_to_keep_the_block(self):
        """两边 PVID 相同就不该拦着释放。

        原实现只要快照里有 PVID 就一律 `untested('native_vlan')`，于是**全网所有
        配了 PVID 的端口永远解除不了**；而 `native_vlan` 早在 1-2 里就解析得出来。
        """
        snap = self._snapshot(link_type="trunk", access_vlan=None, native_vlan=5,
                              allowed_vlans="177 241")
        current = (f"interface {PORT}\n port link-type trunk\n"
                   " port trunk pvid vlan 5\n port trunk allow-pass vlan 177 241\n")
        decision = decide_release(snap, current)
        self.assertTrue(decision.mark_released)
        self.assertEqual(decision.untested, ())

    def test_different_pvid_stays_unsendable(self):
        snap = self._snapshot(link_type="trunk", access_vlan=None, native_vlan=5,
                              allowed_vlans="177 241")
        current = (f"interface {PORT}\n port link-type trunk\n"
                   " port trunk pvid vlan 7\n port trunk allow-pass vlan 177 241\n")
        decision = decide_release(snap, current)
        self.assertFalse(decision.mark_released)
        self.assertIn("native_vlan", decision.untested)
        self.assertFalse(decision.sendable)


if __name__ == "__main__":
    unittest.main()
