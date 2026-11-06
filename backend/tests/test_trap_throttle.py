"""钉住 `trap_throttle.decide()` 的七种结局，**每种都配反向用例**。

## 为什么这一整个文件都是「反向用例 + 顺序」

「验证某参数不重要，必须配反向用例」（AGENTS）。只说「上联口被丢掉」不够——
如果所有口都被丢掉，那条断言照样绿。所以每条抑制都要有「不该丢的照常放行」。

顺序也是判据：**自激判定必须排在去抖之前**。若排在后面，我们自己 `shutdown`
产生的 linkDown 会先占掉 `(source_ip, ifindex)` 的去抖槽，紧接着的真实事件
也被同一条规则吃掉——两条都丢，而日志上显示「去抖正常工作」。

## 本期语义

拍板 4：trap 不驱动采集。所以这些判据本期**只产生计数**，
菜单上写「判据已就位，当前不驱动采集」，**不许写「四条抑制已生效」**。
本文件测的是判据本身，不是「它拦住了多少采集」。
"""

import unittest

from netpulse import trap_throttle as tt

SOURCE = "192.127.241.27"
OTHER_SOURCE = "192.127.241.28"
IFINDEX = 8


def _decide(**overrides):
    kwargs = dict(
        trap_oid=tt.LINK_DOWN,
        source_ip=SOURCE,
        ifindex=IFINDEX,
        now=1_000_000.0,
    )
    kwargs.update(overrides)
    return tt.decide(**kwargs)


class WhitelistTests(unittest.TestCase):
    def test_link_down_and_link_up_are_the_only_types_kept(self):
        self.assertEqual(tt.classify_trap(tt.LINK_DOWN), "link_down")
        self.assertEqual(tt.classify_trap(tt.LINK_UP), "link_up")

    def test_management_plane_login_is_ignored(self):
        """`hwUserLogin` 是 11-06 那 9 条里的 3 条。**它不是链路事件。**

        不挡掉的话，500 条环形列表会被「谁登过交换机」刷满，
        「近期事件」这个界面就废了。
        """
        decision = _decide(trap_oid="1.3.6.1.4.1.2011.5.25.207.2.2")
        self.assertFalse(decision.accepted)
        self.assertEqual(decision.reason, tt.IGNORED_TYPE)

    def test_mstp_forwarding_is_ignored_this_round(self):
        """`hwMstpiPortStateForwarding` 是链路**可用**信号，但本期白名单里没有。

        本期用 `linkUp` 表示「端口 up」，误差量级 = 两者相差的 263 毫秒（实测）。
        把 MSTP 纳入白名单是一次单独拍板，**不在这里顺手加**。
        """
        decision = _decide(trap_oid="1.3.6.1.4.1.2011.5.25.42.4.2.1")
        self.assertEqual(decision.reason, tt.IGNORED_TYPE)

    def test_missing_trap_oid_is_undecodable_not_silently_dropped(self):
        decision = _decide(trap_oid="")
        self.assertEqual(decision.reason, tt.IGNORED_TYPE)
        self.assertIn("缺少", decision.detail)


class SelfLoopTests(unittest.TestCase):
    def test_source_under_our_lock_is_dropped(self):
        """源 IP 对应的设备正持有 per-host 锁 ⇒ 我们自己刚发的命令。"""
        decision = _decide(locked_switch_ids={3172},
                           ip_by_switch={3172: SOURCE})
        self.assertEqual(decision.reason, tt.SELF_LOOP)

    def test_other_device_is_not_dropped(self):
        """**反向**：别的设备被锁着，不能把这条也吃掉。"""
        decision = _decide(locked_switch_ids={9999},
                           ip_by_switch={9999: OTHER_SOURCE})
        self.assertTrue(decision.accepted)

    def test_self_loop_wins_over_debounce(self):
        """同一秒、同端口、有前序事件时，仍记 `self_loop_dropped` 而不是 `debounce`。

        这条是顺序判据：反过来的话，我们自己产生的事件会占掉去抖槽，
        把紧随其后的真实事件也挡成 `suppressed_debounce`。
        """
        decision = _decide(now=1_000_005.0, last_seen_at=1_000_000.0,
                           locked_switch_ids={3172}, ip_by_switch={3172: SOURCE})
        self.assertEqual(decision.reason, tt.SELF_LOOP)

    def test_empty_lock_set_short_circuits_without_touching_the_map(self):
        """锁集合为空时不许去查映射（也不许因为映射是 None 而抛）。"""
        decision = _decide(locked_switch_ids=set(), ip_by_switch=None)
        self.assertTrue(decision.accepted)

    def test_held_by_us_needs_matching_ip_not_just_a_lock(self):
        self.assertFalse(tt.held_by_us(SOURCE, {1, 2}, {1: OTHER_SOURCE, 2: "10.0.0.1"}))
        self.assertTrue(tt.held_by_us(SOURCE, {1, 2}, {2: SOURCE}))
        self.assertFalse(tt.held_by_us("", {1}, {1: ""}))


class FakeRedis:
    def __init__(self, keys):
        self._keys = keys
        self.scanned = 0

    def scan_iter(self, match=None, count=None):
        self.scanned += 1
        for key in self._keys:
            yield key


class LockedSwitchIdTests(unittest.TestCase):
    def test_reads_ids_from_redis_key_suffix(self):
        client = FakeRedis([b"netpulse:hostlock:3172", b"netpulse:hostlock:850"])
        ids, degraded = tt.locked_switch_ids(client)
        self.assertEqual(ids, {3172, 850})
        self.assertFalse(degraded)

    def test_key_without_integer_suffix_is_skipped_not_fatal(self):
        """前缀下混进别的键：跳过那一个，**不整体降级**。

        整体降级的形状是「自激防护静默关掉」，比少读一个键糟得多。
        """
        client = FakeRedis([b"netpulse:hostlock:3172", b"netpulse:hostlock:meta"])
        ids, degraded = tt.locked_switch_ids(client)
        self.assertEqual(ids, {3172})
        self.assertFalse(degraded)

    def test_no_client_is_reported_as_degraded(self):
        """拿不到 Redis ⇒ `degraded=True`。

        这个布尔必须下发：`ok` 与 `degraded` 在观测上是两件事，
        混成一件会让「防护没生效」看起来和「一切正常」一样。
        """
        ids, degraded = tt.locked_switch_ids(None)
        self.assertEqual(ids, set())
        self.assertTrue(degraded)

    def test_broken_client_is_degraded_not_raising(self):
        class Broken:
            def scan_iter(self, **kwargs):
                raise RuntimeError("connection refused")

        ids, degraded = tt.locked_switch_ids(Broken())
        self.assertEqual(ids, set())
        self.assertTrue(degraded)


class UplinkTests(unittest.TestCase):
    def test_uplink_port_is_dropped(self):
        self.assertEqual(_decide(port_role="uplink").reason, tt.SUPPRESSED_UPLINK)

    def test_role_comparison_is_case_and_space_insensitive(self):
        self.assertEqual(_decide(port_role=" UPLINK ").reason, tt.SUPPRESSED_UPLINK)

    def test_access_and_unknown_roles_pass(self):
        """**反向**：`access` 与未知角色都必须放行。

        未知角色放行是刻意的：`switch_ports` 里没录过的口不能因为「不确定」
        就被当成上联口——那样第一次接入的设备永远收不到事件。
        """
        self.assertTrue(_decide(port_role="access").accepted)
        self.assertTrue(_decide(port_role=None).accepted)
        self.assertTrue(_decide(port_role="").accepted)


class RecentCollectTests(unittest.TestCase):
    def test_within_60_seconds_is_dropped(self):
        self.assertEqual(_decide(now=1_000_030.0, last_collect_at=1_000_000.0).reason,
                         tt.SUPPRESSED_RECENT_COLLECT)

    def test_beyond_60_seconds_passes(self):
        self.assertTrue(_decide(now=1_000_061.0, last_collect_at=1_000_000.0).accepted)

    def test_boundary_is_strict(self):
        """正好 60 秒放行：边界写成 `<=` 会让窗口永久长一秒。"""
        self.assertTrue(_decide(now=1_000_060.0, last_collect_at=1_000_000.0).accepted)


class DebounceTests(unittest.TestCase):
    def test_same_port_within_ten_seconds_is_merged(self):
        self.assertEqual(_decide(now=1_000_005.0, last_seen_at=1_000_000.0).reason,
                         tt.SUPPRESSED_DEBOUNCE)

    def test_same_port_beyond_ten_seconds_passes(self):
        self.assertTrue(_decide(now=1_000_011.0, last_seen_at=1_000_000.0).accepted)

    def test_another_switch_on_the_same_ifindex_is_not_merged(self):
        """**键里必须有 `source_ip`**。

        反例：两台设备的 8 号口同一秒 up。按 `ifindex` 去抖会把第二台吃掉，
        而它们是两件真实的事。`debounce_key` 里含 IP 就是为了这条。
        """
        self.assertEqual(tt.debounce_key(SOURCE, IFINDEX),
                         f"{SOURCE}|{IFINDEX}")
        self.assertNotEqual(tt.debounce_key(SOURCE, IFINDEX),
                            tt.debounce_key(OTHER_SOURCE, IFINDEX))

    def test_link_down_then_link_up_24s_apart_are_two_events(self):
        """实测一次插拔的 linkDown→linkUp 相隔 24~44 秒 ⇒ **两条都要留**。

        这条防的是「把去抖窗口调大到 60 秒」那种改法：它会合并一次完整插拔，
        于是 lose 掉「中间断开过」这个事实。
        """
        down = _decide(now=1_000_000.0)
        up = _decide(trap_oid=tt.LINK_UP, now=1_000_024.0, last_seen_at=1_000_000.0)
        self.assertTrue(down.accepted)
        self.assertTrue(up.accepted)


class QueueTests(unittest.TestCase):
    def test_full_queue_drops_newest(self):
        self.assertEqual(_decide(queue_depth=100, queue_limit=100).reason,
                         tt.SUPPRESSED_QUEUE_FULL)

    def test_queue_below_limit_passes(self):
        self.assertTrue(_decide(queue_depth=99, queue_limit=100).accepted)

    def test_no_limit_means_unbounded_check_disabled(self):
        self.assertTrue(_decide(queue_depth=10_000).accepted)


class ReasonVocabularyTests(unittest.TestCase):
    def test_every_outcome_has_its_own_counting_key(self):
        """十个结局**不许重名**：它们要对得上 §3.4 的对账公式。

        重名的形状是「`suppressed_*` 与 `self_loop_dropped` 挤在一个计数里」，
        于是「我们自己的动作产生了多少噪声」永远算不出来。
        三个归一失败桶也不许合并——处置方式完全不同（见 `trap_throttle` 注释）。
        """
        reasons = {
            tt.ACCEPTED, tt.IGNORED_TYPE, tt.SELF_LOOP, tt.SUPPRESSED_UPLINK,
            tt.SUPPRESSED_RECENT_COLLECT, tt.SUPPRESSED_DEBOUNCE,
            tt.SUPPRESSED_QUEUE_FULL, tt.UNDECODED, tt.IFINDEX_MISMATCH,
            tt.MISCONFIGURED_MIBS,
        }
        self.assertEqual(len(reasons), 10)

    def test_suppression_is_explicitly_not_device_side(self):
        """设备侧抑制本期**未实现**，读数里必须显式写明，不许留空让人误读成双向。"""
        self.assertEqual(tt.DEVICE_SIDE_SUPPRESSION, "not_implemented")


if __name__ == "__main__":
    unittest.main()
