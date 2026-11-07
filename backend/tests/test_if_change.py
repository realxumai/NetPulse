"""`if_change` 的规则测试。

## 这些测试在守什么

1. **`0` 必须被当成「没变过」，不是「没采到」** —— 这一条最要紧，
   错了会把一次「55 个口没变化」渲染成「55 个口缺数据」。
2. **TimeTicks 是 1/100 秒** —— 错成毫秒算出来的时刻**仍然像一个合理时间戳**，
   不会报错，只会差 100 倍，所以必须用「算出来应该等于某个已知时刻」来钉。
3. **`ifLastChange > sysUpTime` 必须报错** —— 静默夹逼会把脏数据渲染成正常时间戳。
4. **`changed_since` 只认变大** —— 设备重启会让它归零，
   把重启当成一次接口变化会凭空造出假事件。
5. **★ 不标定 `K` 就不许给绝对时刻（2026-11-07 新增）** —— 旧版函数签名里
   没有 `K`，默认按 `K=0` 算，正是模块文档自己警告的那个 bug。
   现在「不传」与「传 `0.0`」是两件不同的事，测试把两者分开钉住。

`test_oid_sources.py` 另外对着 `vendor/mibs/huawei/IF-MIB` 原文数一遍列序，
确认 `ifLastChange` 真的是第 9 个子列（`.9`）—— 那是本仓库栽过 6 次的坑。
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from netpulse.if_change import (
    ABSOLUTE_CALIBRATED,
    ABSOLUTE_NEVER,
    ABSOLUTE_UNCALIBRATED,
    NEVER_CHANGED,
    TICKS_PER_SECOND,
    IfChange,
    changed_since,
    decode_if_last_change,
    observed_k_upper_bound,
)

TZ = timezone(timedelta(hours=8))
SAMPLED = datetime(2026, 10, 16, 14, 30, 0, tzinfo=TZ)


class DecodeTests(unittest.TestCase):
    def test_zero_is_never_changed_not_missing(self):
        """★ 最要紧的一条：0 是有效值。"""
        out = decode_if_last_change(7, "0", 19_006_385, SAMPLED)
        self.assertTrue(out.never_changed)
        self.assertIsNone(out.changed_at)
        self.assertIsNone(out.age_seconds)
        # 关键：`raw_ticks` 必须**如实保留 0**，不能变成 None ——
        # 上层要能区分「设备说没变过」与「这一格没读到」。
        self.assertEqual(out.raw_ticks, NEVER_CHANGED)

    def test_decodes_to_the_expected_instant(self):
        """设备 19006385 tick 时说该口在 18917307 tick 时变过 → 890.78 秒前。"""
        out = decode_if_last_change(7, "18917307", 19_006_385, SAMPLED,
                                    k_seconds=0.0)
        self.assertFalse(out.never_changed)
        self.assertEqual(out.changed_at, SAMPLED - timedelta(seconds=890.78))
        self.assertAlmostEqual(out.age_seconds, 890.78, places=3)

    def test_ticks_are_hundredths_of_a_second(self):
        """钉住单位：100 tick = 1 秒。用毫秒算会差 100 倍却看起来正常。"""
        out = decode_if_last_change(3, "1000", 2000, SAMPLED, k_seconds=0.0)
        self.assertEqual(out.changed_at, SAMPLED - timedelta(seconds=10))
        self.assertEqual(TICKS_PER_SECOND, 100)

    def test_same_instant_with_sys_uptime_is_the_sample_time(self):
        out = decode_if_last_change(3, "2000", 2000, SAMPLED, k_seconds=0.0)
        self.assertEqual(out.changed_at, SAMPLED)

    def test_accepts_int_and_str(self):
        """pysnmp 有时给对象、有时给字符串，两种都要收。"""
        a = decode_if_last_change(3, 1000, 2000, SAMPLED, k_seconds=0.0)
        b = decode_if_last_change(3, "1000", 2000, SAMPLED, k_seconds=0.0)
        self.assertEqual(a, b)

    def test_rejects_value_greater_than_sys_uptime(self):
        """协议上不可能。出现就是两列不是同一时刻的快照 —— 必须报错。"""
        with self.assertRaises(ValueError) as ctx:
            decode_if_last_change(7, "2000", 1000, SAMPLED)
        self.assertIn("同一时刻", str(ctx.exception))

    def test_rejects_non_integer_and_negative(self):
        for bad in ("abc", "", None, "-1"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    decode_if_last_change(7, bad, 2000, SAMPLED)

    def test_never_changed_is_a_distinct_state(self):
        """★ 「变过」与「从没变过」必须是两种可区分的状态，
        而不只是 `raw_ticks` 不同（那两个数本来就不一样，看不出问题）。"""
        same = decode_if_last_change(3, "1000", 2000, SAMPLED, k_seconds=0.0)
        never = decode_if_last_change(3, "0", 2000, SAMPLED)
        self.assertTrue(same.changed_at is not None)
        self.assertTrue(never.changed_at is None)
        self.assertNotEqual(same.never_changed, never.never_changed)
        # 且「变过」那个必须有年龄，「没变过」那个必须没有 ——
        # 上层要靠 age_seconds 区分「多久前变的」与「不知道」。
        self.assertIsNotNone(same.age_seconds)
        self.assertIsNone(never.age_seconds)

    def test_dataclass_is_hashable_and_frozen(self):
        """要能放进集合与当字典键（跨轮比较时按 ifIndex 建索引）。"""
        a = decode_if_last_change(3, "1000", 2000, SAMPLED, k_seconds=0.0)
        b = decode_if_last_change(3, "1000", 2000, SAMPLED, k_seconds=0.0)
        self.assertEqual(a, b)
        self.assertEqual(len({a, b}), 1)
        with self.assertRaises(Exception):
            a.ifindex = 4  # type: ignore[misc]


class CalibrationTests(unittest.TestCase):
    """`K` 的缺口（2026-11-07 修）：文档警告「漏掉 K 会系统性早几分钟」，
    旧版函数的签名里却根本没有 K，默认就按 K=0 给绝对时刻。
    """

    # `.27` 2026-11-06 两次实验里，stamp 前进后的 age 复位值（16 次事件）。
    DOT27_AGE_RESETS = [
        286.9, 285.9, 286.3, 287.5, 287.1, 285.3, 286.6, 287.2,
        288.1, 286.4, 287.7, 285.9, 287.6, 285.7, 286.2, 285.7,
    ]

    def test_without_k_no_absolute_time_is_returned(self):
        """★ 不标定 ⇒ `changed_at` 必须是 None，但相对量仍要给。"""
        out = decode_if_last_change(8, "18917307", 19_006_385, SAMPLED)
        self.assertTrue(out.uncalibrated)
        self.assertEqual(out.absolute_time, ABSOLUTE_UNCALIBRATED)
        self.assertIsNone(out.changed_at)
        self.assertIsNone(out.age_seconds)
        self.assertAlmostEqual(out.raw_age_seconds, 890.78, places=3)
        self.assertFalse(out.never_changed)

    def test_explicit_zero_is_a_deliberate_decision_not_a_default(self):
        """「确认这台符合标准 IF-MIB」要显式表态；不传与传 0.0 不许同形。"""
        default = decode_if_last_change(8, "18917307", 19_006_385, SAMPLED)
        explicit = decode_if_last_change(8, "18917307", 19_006_385, SAMPLED,
                                         k_seconds=0.0)
        self.assertEqual(explicit.absolute_time, ABSOLUTE_CALIBRATED)
        self.assertEqual(explicit.changed_at, SAMPLED - timedelta(seconds=890.78))
        self.assertNotEqual(default.absolute_time, explicit.absolute_time)
        self.assertIsNone(default.changed_at)
        self.assertIsNotNone(explicit.changed_at)

    def test_k_shifts_the_instant_later_not_earlier(self):
        """`变化时刻 = 采样时刻 − (age − K)`：K 越大，算出的时刻越**晚**。
        方向写反会变成「再加一次偏差」，而结果仍是个看起来合理的时间戳。
        """
        zero = decode_if_last_change(8, "18917307", 19_006_385, SAMPLED,
                                     k_seconds=0.0)
        calibrated = decode_if_last_change(8, "18917307", 19_006_385, SAMPLED,
                                           k_seconds=285.5)
        self.assertEqual(calibrated.changed_at - zero.changed_at,
                         timedelta(seconds=285.5))
        self.assertAlmostEqual(calibrated.age_seconds, 890.78 - 285.5, places=3)
        self.assertAlmostEqual(calibrated.raw_age_seconds, 890.78, places=3)

    def test_k_larger_than_age_is_rejected_not_clamped(self):
        """K > age 会把变化时刻算到采样时刻**之后**，静默夹逼又是一个假时刻。"""
        with self.assertRaises(ValueError) as ctx:
            decode_if_last_change(8, "1900", 2000, SAMPLED, k_seconds=5.0)
        self.assertIn("标定值大于", str(ctx.exception))

    def test_negative_k_is_rejected(self):
        with self.assertRaises(ValueError):
            decode_if_last_change(8, "1000", 2000, SAMPLED, k_seconds=-1)

    def test_three_states_are_mutually_exclusive(self):
        never = decode_if_last_change(8, "0", 2000, SAMPLED)
        unknown = decode_if_last_change(8, "1000", 2000, SAMPLED)
        known = decode_if_last_change(8, "1000", 2000, SAMPLED, k_seconds=0.0)
        self.assertEqual(
            {never.absolute_time, unknown.absolute_time, known.absolute_time},
            {ABSOLUTE_NEVER, ABSOLUTE_UNCALIBRATED, ABSOLUTE_CALIBRATED})
        # 「从没变过」与「未标定」的 changed_at 都是 None，必须靠状态分开。
        self.assertIsNone(never.changed_at)
        self.assertIsNone(unknown.changed_at)
        self.assertNotEqual(never.absolute_time, unknown.absolute_time)
        self.assertTrue(never.never_changed)
        self.assertTrue(unknown.uncalibrated)
        # 0 是有效值，不是缺数据：raw_ticks 如实保留。
        self.assertEqual(never.raw_ticks, NEVER_CHANGED)
        self.assertIsNone(never.raw_age_seconds)

    def test_k_observation_is_an_upper_bound_not_a_median(self):
        """age = K + 检测延迟 ⇒ 每次观测都 ≥ K，最紧上界是 min。
        取中位数会系统性高估 K（这台会高估 1.45 秒）。"""
        import statistics
        bound = observed_k_upper_bound(self.DOT27_AGE_RESETS)
        self.assertAlmostEqual(bound, 285.3, places=2)
        self.assertLess(bound, statistics.median(self.DOT27_AGE_RESETS))
        self.assertAlmostEqual(statistics.median(self.DOT27_AGE_RESETS) - bound,
                               1.2, places=2)

    def test_empty_or_negative_observations_cannot_calibrate(self):
        """没有已知事件就不许凭空标定一台（返回 0 等于偷偷按 K=0 算）。"""
        with self.assertRaises(ValueError):
            observed_k_upper_bound([])
        with self.assertRaises(ValueError):
            observed_k_upper_bound([285.3, -1.0])

    def test_a_single_offline_snapshot_cannot_separate_k_from_age(self):
        """★ 一个方程两个未知数：静止很久的口与「K 很大」读数逐字相同。
        所以离线快照只能给 raw_age，不能据此标定 K。"""
        stale = decode_if_last_change(8, "78998216", 84088218, SAMPLED)
        self.assertTrue(stale.uncalibrated)
        self.assertAlmostEqual(stale.raw_age_seconds, 50900.02, places=2)
        self.assertIsNone(stale.changed_at)


class ChangedSinceTests(unittest.TestCase):
    def test_detects_a_bump_between_two_samples(self):
        """★ 上下两次同侧时 `ifOperStatus` 看不出差别，`ifLastChange` 能。"""
        prev = {7: 1_000, 8: 2_000}
        cur = {7: 1_000, 8: 2_500}       # 8 抖了一下又回到同一侧
        self.assertEqual(changed_since(prev, cur), {8})

    def test_ignores_unchanged_and_new_entries(self):
        prev = {7: 1_000}
        self.assertEqual(changed_since(prev, {7: 1_000}), set())
        # 新出现的行不是「变了」，是「新纳管」
        self.assertEqual(changed_since(prev, {7: 1_000, 99: 5_000}), set())

    def test_reset_to_zero_is_not_an_event(self):
        """★ 设备重启 → ifLastChange 归零变小。那是计数器归零，不是接口变了。"""
        prev = {7: 1_000}
        self.assertEqual(changed_since(prev, {7: 0}), set())

    def test_zero_stays_zero_is_not_an_event(self):
        self.assertEqual(changed_since({7: 0}, {7: 0}), set())

    def test_empty_previous_round_detects_nothing(self):
        """首轮没有上一轮可比，不能把整表都报成「变了」。"""
        self.assertEqual(changed_since({}, {7: 1, 8: 2}), set())


if __name__ == "__main__":
    unittest.main()