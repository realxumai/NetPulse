"""设备状态与采样新鲜度**拆成两个维度**的回归（2026-11-04，V7 §26.3）。

## 为什么要这一组

`display_state` 是互斥派生链（停摆 > 停采 > 未配置 > 采样过期 > 状态本身），
`stale` 会把 `online` 整个盖掉。2026-11-04 实测排程积压（77 台里 74 台逾期、
心跳 5~10 分钟前），于是整张设备状态页只剩「采样过期」——运维读不到
「这台到底在不在线」，而这两件事的成因与处置完全不同：

- 采样过期 → 查采集侧（`P` / `W` / 写放大 / 派发积压）；
- 不在线 → 查网络侧（关机 / 断网 / ACL / community）。

拆开之后有两件事**不许退回去**：

1. `reach_state` 不因采样过期而改变（否则这一组用例全红）；
2. 采样过期时状态列必须能看出「这个结论有多旧」——数据侧由 `age_sec` 下发，
   界面渲染「数据 N 分钟前」。**拆维不是拿旧数据当现在。**

全部用例不连设备、不连达梦：`_row` 是纯函数，喂假对象即可。
"""

import datetime
import unittest
from types import SimpleNamespace

from netpulse.status_service import _row, load_state_of

NOW = datetime.datetime(2026, 11, 4, 10, 0, 0)
THRESHOLD = 300


def _ago(seconds: int) -> datetime.datetime:
    return NOW - datetime.timedelta(seconds=seconds)


def _switch(**kw) -> SimpleNamespace:
    base = dict(id=1, name="SW-1", ip_address="10.0.0.1", is_active=True,
                collect_paused=False, collect_paused_at=None, collect_paused_note=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _status(**kw) -> SimpleNamespace:
    base = dict(state="online", observed_at=_ago(30), state_since=_ago(3600),
                icmp_ok=True, icmp_rtt_ms=3, snmp_ok=True, uptime_seconds=100,
                cpu_percent=5, mem_percent=20, collect_ok=True, last_error=None,
                round_no=10)
    base.update(kw)
    return SimpleNamespace(**base)


def _row_of(switch=None, status=None, *, stalled=False, threshold=THRESHOLD) -> dict:
    return _row(switch or _switch(), status, now=NOW, threshold_sec=threshold,
                stalled=stalled, availability={}, flapping=False)


class ReachAndFreshAreSeparateTests(unittest.TestCase):
    def test_a_stale_but_online_switch_stays_online(self):
        """★ 这一条就是本次要修的病：过期不许改写「在线」。"""
        row = _row_of(status=_status(observed_at=_ago(600)))
        self.assertEqual(row["reach_state"], "online")
        self.assertEqual(row["reach_label"], "在线")
        self.assertEqual(row["freshness"], "stale")
        self.assertEqual(row["age_sec"], 600)
        # 兼容字段仍是混维的 `stale`，**它还在**，只是新界面不再拿它画状态列。
        self.assertEqual(row["display_state"], "stale")

    def test_a_fresh_online_switch_is_fresh(self):
        row = _row_of(status=_status(observed_at=_ago(30)))
        self.assertEqual(row["reach_state"], "online")
        self.assertEqual(row["freshness"], "fresh")
        self.assertEqual(row["age_sec"], 30)

    def test_a_stalled_whole_network_does_not_flip_reach(self):
        """停摆是**全局**事实：它让采样全部过期，但不许把设备判成离线（D16）。"""
        row = _row_of(status=_status(observed_at=_ago(30)), stalled=True)
        self.assertEqual(row["reach_state"], "online")
        self.assertEqual(row["freshness"], "fresh")
        self.assertEqual(row["display_state"], "stale")

    def test_threshold_is_the_only_judge_of_freshness(self):
        """阈值两边各差 1 秒——边界不许靠「大概」判。"""
        just_in = _row_of(status=_status(observed_at=_ago(THRESHOLD - 1)))
        just_out = _row_of(status=_status(observed_at=_ago(THRESHOLD + 1)))
        self.assertEqual(just_in["freshness"], "fresh")
        self.assertEqual(just_out["freshness"], "stale")
        self.assertEqual(just_out["reach_state"], "online")


class NoDataHasTwoMeaningsTests(unittest.TestCase):
    def test_never_sampled_is_never_on_both_sides(self):
        row = _row_of(status=None)
        self.assertEqual(row["reach_state"], "never")
        self.assertEqual(row["freshness"], "never")
        self.assertIsNone(row["age_sec"])
        self.assertIsNone(row["state"])

    def test_paused_is_its_own_reach_state(self):
        row = _row_of(switch=_switch(collect_paused=True,
                                     collect_paused_at=_ago(120),
                                     collect_paused_note="退网"),
                      status=_status(observed_at=_ago(600)))
        self.assertEqual(row["reach_state"], "paused")
        # 停采不改变「这条数据有多旧」的事实
        self.assertEqual(row["freshness"], "stale")
        self.assertEqual(row["paused_info"]["note"], "退网")

    def test_unconfigured_is_a_reach_state_not_a_freshness_state(self):
        row = _row_of(status=_status(state="unconfigured", observed_at=_ago(20)))
        self.assertEqual(row["reach_state"], "unconfigured")
        self.assertEqual(row["freshness"], "fresh")


class NotesFollowReachNotDisplayTests(unittest.TestCase):
    """note 是设备侧线索，**过期时更该看见**，不许被 stale 吞掉。"""

    def test_icmp_note_survives_staleness(self):
        row = _row_of(status=_status(state="unreachable", icmp_ok=None,
                                     observed_at=_ago(900)))
        self.assertEqual(row["display_state"], "stale")
        self.assertEqual(row["reach_state"], "unreachable")
        self.assertIn("ICMP 未启用", row["note"])

    def test_collect_failure_note_survives_staleness(self):
        row = _row_of(status=_status(collect_ok=False, observed_at=_ago(900)))
        self.assertEqual(row["freshness"], "stale")
        self.assertEqual(row["note"], "本轮采集失败")


class LoadFreshnessTests(unittest.TestCase):
    """负载读数的年龄与“超龄”判定（2026-12-09，V7 §26.6）。"""

    def _row_with_load(self, status, *, stale_after=3000):
        return _row(_switch(), status, now=NOW, threshold_sec=THRESHOLD,
                    stalled=False, availability={}, flapping=False,
                    load_stale_after_sec=stale_after)

    def test_fresh_load_is_not_stale(self):
        row = self._row_with_load(_status(load_observed_at=_ago(30)))
        self.assertEqual(row["load_age_sec"], 30)
        self.assertFalse(row["load_stale"])

    def test_old_load_is_stale_even_when_device_is_online(self):
        """设备在线但很久没读到负载，旧值仍不是当前值。"""
        row = self._row_with_load(_status(load_observed_at=_ago(7200)))
        self.assertEqual(row["load_age_sec"], 7200)
        self.assertTrue(row["load_stale"])

    def test_never_read_load_is_none_not_stale(self):
        """从未读过 ≠ 超龄：时间戳为空时不许给超龄样式。"""
        row = self._row_with_load(_status(load_observed_at=None))
        self.assertIsNone(row["load_age_sec"])
        self.assertIsNone(row["load_stale"])
        self.assertIsNone(row["load_observed_at"])

    def test_load_staleness_does_not_change_reach(self):
        row = self._row_with_load(_status(state="unreachable", icmp_ok=False,
                                         snmp_ok=False, load_observed_at=_ago(600000)))
        self.assertEqual(row["reach_state"], "unreachable")
        self.assertTrue(row["load_stale"])

    def test_helper_returns_none_for_missing_timestamp(self):
        observed, age, stale = load_state_of(
            SimpleNamespace(load_observed_at=None), now=NOW, stale_after_sec=3000)
        self.assertIsNone(observed)
        self.assertIsNone(age)
        self.assertIsNone(stale)


if __name__ == "__main__":
    unittest.main()
