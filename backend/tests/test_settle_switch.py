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

    # ---- 任务 1（2026-11-04）：非终端 sighting 不写台账 ---------------------
    # 实测基线（`test/2026-11-03-per-device-write-amplification/NOTES.md`）：
    # 单次轮询重写台账 275 行（p90 392），而 `switch_ports.mac_count` 里
    # **终端口 700 / 非终端口 20160 个 MAC**——放大几乎全部来自「非终端位置也建行」。
    # 下面四条钉的是「收哪些」与「绝不能收掉哪一行」，第三条尤其重要：
    # 收错的后果不是慢，是**把在线终端写成离线**。

    def test_non_terminal_only_new_mac_is_not_written(self):
        """新 MAC 只在上联口看到 → 不建行、不写 `appear` 历史，但**告警照出**。"""
        outcome = settle_switch(
            [], [_sighting(1, "aa", port=9, role="uplink", name="GE0/0/9")],
            1, period_sec=150)
        self.assertEqual(outcome.rows, {}, "非终端的新 MAC 不该进台账")
        self.assertEqual(outcome.history, [], "更不该写 appear 位置历史")
        self.assertEqual(outcome.ignored_non_terminal, 1)
        self.assertEqual([(e["event_type"], e.get("reason")) for e in outcome.events],
                         [("unauthorized", "uplink_only")],
                         "AGENTS：unauthorized 只看白名单，与 port.role 无关——告警不许少")

    def test_row_on_this_switch_seen_only_on_trunk_stays_online(self):
        """**P0-1**：行原本在本台、这一轮只在干道被看到 → 仍复位 `miss_rounds`，不许漂成离线。

        `P=150` 时阈值 `ceil(300/150)+1 = 3`，所以「不更新已有行」这种写法
        三轮就把在线终端写成 `offline` 并补一条假 `disappear`。这条用例就是那脚刹车。
        """
        rows = [LedgerRow(mac="aa", current_switch_id=1, current_port_ifindex=7,
                          miss_rounds=2, status="online")]
        outcome = settle_switch(
            rows, [_sighting(1, "aa", port=42, role="unknown", name="Eth-Trunk1")],
            1, period_sec=150)
        row = outcome.rows["aa"]
        self.assertEqual(row.miss_rounds, 0, "本台的行必须照常复位")
        self.assertEqual(row.status, "online")
        self.assertFalse(row.not_a_place)
        self.assertEqual([item["change_type"] for item in outcome.history], [],
                         "不该有 disappear")
        self.assertEqual(outcome.ignored_non_terminal, 0, "这一类不算被跳过")

    def test_row_of_another_switch_is_flagged_not_written(self):
        """位置在别的台上、本台只在干道看到 → 标 `not_a_place`，由 `persist_switch` 跳过。

        这一支防的是「预读比终端集合宽」的时候：行已经在 `rows` 里了，
        不打标记就会被原样写回，还多刷一次 `last_seen`（那正是要省的写入）。
        """
        rows = [LedgerRow(mac="aa", current_switch_id=2, current_port_ifindex=7,
                          miss_rounds=1, status="online")]
        outcome = settle_switch(
            rows, [_sighting(1, "aa", port=42, role="unknown", name="Eth-Trunk1")],
            1, period_sec=150)
        self.assertTrue(outcome.rows["aa"].not_a_place)
        self.assertEqual(outcome.rows["aa"].miss_rounds, 1, "不许动别人名下的行")
        self.assertEqual(outcome.ignored_non_terminal, 1)

    def test_trunk_sighting_does_not_make_it_flap(self):
        """**P0-4**：窗口里另一台有这一条，但本台只在干道看到 → 不判 `mac_flap`。

        旧顺序是先判 `others` 再判 `places`，于是核心机 `Eth-Trunk1` 上的每一个 MAC
        都会让接入机把它写成 `mac_flap`——**不改位置、不出 unauthorized、不投递阻断**，
        而汇聚机每 150 秒续一次窗口、2×P 内不失效。实测 `mac_flap` 近 24 小时 289845 行、
        占全部事件 73.3%（`unauthorized` 只有 51890 行）。
        """
        outcome = settle_switch(
            [], [_sighting(1, "aa", port=42, role="unknown", name="Eth-Trunk1")],
            1, period_sec=150, recent_switch_ids={"aa": {2}})
        self.assertEqual([e["event_type"] for e in outcome.events], ["unauthorized"],
                         "该出的是带 uplink_only 的告警，不是 mac_flap")
        self.assertEqual(outcome.ignored_non_terminal, 1)

    def test_terminal_elsewhere_still_flaps(self):
        """反向用例：本台在**终端口**看到、窗口里另一台也有 → 必须仍判 `mac_flap`。

        没有这一条，上面那条就是把「跨设备移动」的判据整个废掉了。
        """
        outcome = settle_switch(
            [], [_sighting(1, "aa", port=7, role="user", name="GE0/0/7")],
            1, period_sec=150, recent_switch_ids={"aa": {2}})
        self.assertEqual([e["event_type"] for e in outcome.events], ["mac_flap"])
        self.assertEqual(outcome.rows["aa"].current_switch_id, None)

    def test_terminal_only_off_restores_the_2026_11_03_shape(self):
        """灰度位关掉 = 回到改造前的形状（用来在「台账少了」和「判定坏了」之间做二分）。"""
        outcome = settle_switch(
            [], [_sighting(1, "aa", port=9, role="uplink", name="GE0/0/9")],
            1, period_sec=150, terminal_only=False)
        self.assertIn("aa", outcome.rows, "关掉开关就该像以前一样建行")
        self.assertEqual(outcome.ignored_non_terminal, 0)

    def test_whitelisted_non_terminal_mac_writes_no_event(self):
        """白名单里的非终端 MAC：不建行也不出事件，但**计数照记**。"""
        outcome = settle_switch(
            [], [_sighting(1, "aa", port=9, role="uplink", name="GE0/0/9")],
            1, period_sec=150, whitelisted={"aa"})
        self.assertEqual(outcome.events, [])
        self.assertEqual(outcome.ignored_non_terminal, 1)

    def test_counts_and_cascade_still_see_every_sighting(self):
        """AGENTS 硬要求：`port_mac_counts` 按**全部** sighting 数——收台账不许顺手把计数也砍掉。

        （`suspect_cascade` 只对 `role='user'` 的口成立，那是 `recompute_cascade` 的既有判据，
        本条不改它；干道口那一支的断言是「数得到」，不是「标级联」。）
        """
        from netpulse.settlement import port_mac_counts

        sightings = [_sighting(1, f"m{i}", port=42, role="unknown", name="Eth-Trunk1")
                     for i in range(8)]
        ports = [PortState(switch_id=1, port_ifindex=42, role="unknown",
                           port_name="Eth-Trunk1", mac_count_threshold=5)]
        outcome = settle_switch([], sightings, 1, period_sec=150, ports=ports)
        self.assertEqual(port_mac_counts(sightings, {1}), {(1, 42): 8},
                         "干道口的 8 个 MAC 必须照样数出来（落 `switch_ports.mac_count`）")
        self.assertEqual(outcome.ignored_non_terminal, 8, "台账却一行都不写")
        self.assertFalse(outcome.cascade[(1, 42)], "role 不是 user 不标级联（既有判据）")

        # 反向用例：同样是 8 个 MAC，口标成 user 就必须标级联——**该禁阻断的还得禁**。
        user_ports = [PortState(switch_id=1, port_ifindex=7, role="user",
                                 port_name="GE0/0/7", mac_count_threshold=5)]
        user_seen = [_sighting(1, f"m{i}", port=7, role="user", name="GE0/0/7")
                     for i in range(8)]
        outcome2 = settle_switch([], user_seen, 1, period_sec=150, ports=user_ports)
        self.assertTrue(outcome2.cascade[(1, 7)])
        self.assertEqual(outcome2.ignored_non_terminal, 0)
