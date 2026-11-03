"""单设备结算（2026-11-03）：2×P 窗口内的跨设备移动按 flap 处理。

整轮取消后，"同一轮看到两台"这个判据不存在了，改成时间窗口。这里钉的是
窗口带来的三条行为：不再依赖两台设备的结算先后、窗口内的移动不阻断、
窗口内缺席不加 miss。
"""

import unittest

from netpulse.settlement import LedgerRow, PortState, Sighting, settle_switch


def _sighting(switch_id, mac, port=1, role="user", name="GE0/0/1"):
    return Sighting(switch_id=switch_id, port_ifindex=port, port_name=name,
                    role=role, mac=mac)


class SettleSwitchTests(unittest.TestCase):
    def test_move_without_recent_sighting_updates_location(self):
        rows = [LedgerRow(mac="aa", current_switch_id=1, current_port_ifindex=1)]
        outcome = settle_switch(
            rows, [_sighting(1, "aa", port=2)], 1, period_sec=150)
        self.assertEqual(outcome.rows["aa"].current_port_ifindex, 2)
        self.assertIn("move", [item["change_type"] for item in outcome.history])

    def test_cross_switch_window_turns_move_into_flap(self):
        """窗口内另一台也看到过 → mac_flap：不改位置、不产生 unauthorized。"""
        rows = [LedgerRow(mac="aa", current_switch_id=1, current_port_ifindex=1)]
        outcome = settle_switch(
            rows, [_sighting(2, "aa")], 2, period_sec=150,
            recent_switch_ids={"aa": {1, 2}})
        self.assertEqual(outcome.rows["aa"].current_switch_id, 1,
                         "flap 期间不许把位置改到另一台")
        self.assertEqual([e["event_type"] for e in outcome.events], ["mac_flap"])
        self.assertEqual(outcome.rows["aa"].miss_rounds, 0)

    def test_absent_but_seen_elsewhere_is_not_counted(self):
        rows = [LedgerRow(mac="aa", current_switch_id=1, current_port_ifindex=1)]
        outcome = settle_switch(
            rows, [], 1, period_sec=150, recent_switch_ids={"aa": {2}})
        self.assertEqual(outcome.rows["aa"].miss_rounds, 0,
                         "刚搬走的 MAC 不能被先结算的那台推进离线计数")
        self.assertEqual(outcome.rows["aa"].status, "online")

    def test_absent_reaches_limit_and_writes_one_offline_event(self):
        rows = [LedgerRow(mac="aa", current_switch_id=1, miss_rounds=2)]
        outcome = settle_switch(rows, [], 1, period_sec=150)
        self.assertEqual(outcome.rows["aa"].status, "offline")
        self.assertEqual([item["change_type"] for item in outcome.history],
                         ["disappear"])

    def test_second_absent_past_limit_does_not_repeat_disappear(self):
        rows = [LedgerRow(mac="aa", current_switch_id=1, miss_rounds=3,
                          status="offline")]
        outcome = settle_switch(rows, [], 1, period_sec=150)
        self.assertEqual(outcome.history, [])

    def test_uplink_only_is_not_a_location(self):
        rows = [LedgerRow(mac="aa", current_switch_id=1, current_port_ifindex=1)]
        outcome = settle_switch(
            rows, [_sighting(1, "aa", port=9, role="uplink", name="GE0/0/9")],
            1, period_sec=150)
        self.assertEqual(outcome.events[0]["event_type"], "unauthorized")
        self.assertEqual(outcome.events[0]["reason"], "uplink_only")
        self.assertEqual(outcome.rows["aa"].current_port_ifindex, 1)

    def test_two_terminal_ports_on_one_switch_is_multi_port(self):
        rows = [LedgerRow(mac="aa")]
        outcome = settle_switch(
            rows, [_sighting(1, "aa", port=1), _sighting(1, "aa", port=2)],
            1, period_sec=150)
        self.assertEqual(outcome.events[0]["reason"], "multi_port_same_switch")
        self.assertIsNone(outcome.rows["aa"].current_switch_id)

    def test_other_switch_rows_are_untouched(self):
        """只处理本台的行：另一台名下的行不该被这台推进或改写。"""
        rows = [LedgerRow(mac="bb", current_switch_id=2, current_port_ifindex=1,
                          miss_rounds=1)]
        outcome = settle_switch(rows, [], 1, period_sec=150)
        self.assertEqual(outcome.rows["bb"].miss_rounds, 1)

    def test_offline_limit_matches_period(self):
        rows = [LedgerRow(mac="aa", current_switch_id=1, miss_rounds=2)]
        # P=60 → limit=ceil(300/60)+1=6；2 不该到离线
        outcome = settle_switch(rows, [], 1, period_sec=60)
        self.assertNotEqual(outcome.rows["aa"].status, "offline")
