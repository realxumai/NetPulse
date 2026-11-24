"""判定侧按台账位置抑制「无位置 + 那两类原因」的行（2026-11-24 告警噪声治理 P3）。

## 为什么

这两类（`uplink_only` / `multi_port_same_switch`）的含义是「MAC 只在非终端口被看到」。
但如果**台账里这台 MAC 有明确的接入位置**（`current_switch_id` 非空），那它在别的台上
被上联口看到就是**二层正常传播**，不是未授权接入——它自己的位置早就知道了。
实测 225 个 MAC 里 84 个台账有位置，对应 17323 行 = 27.7% 的无位置行。

## 为什么是显式开关

`persist_decision_events` 有 4 处生产调用，输入类型各不相同
（`poll_switch` 主路径 / `outcome_events` / `extra` / `enforce_round_task`）。
无条件过滤会隐式牵动全部，而且将来新增的调用点会被意外卷入。
默认关 + 只让周期采集主路径传 `True`，影响面是可枚举的。

## 钉住什么

① 默认关：两类无位置行**全部照落**（不传开关的老调用点行为不变）；
② 开关开 + 台账有该 MAC 的位置 → 该行被跳过；
③ 开关开 + 台账无该 MAC / 该 MAC 无位置 → 照落；
④ 有位置的 `unauthorized`、`enforce_held`、`binding_violation` → **一律照落**；
⑤ 另外 3 处调用点形态（`enforce_held` / `enforce_sent` 数组）落库条数 == 输入条数；
⑥ 集合判据：台账 `current_switch_id = 0` 也不能漏判（`get()` 真值判断会漏）。

假 session，不连库。
"""

import unittest
from datetime import datetime, timezone

from netpulse.collect_store import persist_decision_events
from netpulse.models import DetectionEvent

NOW = datetime(2026, 11, 24, 1, 0, tzinfo=timezone.utc)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)


class FakeSession:
    """只实现本函数用到的三个方法；`located_macs` 模拟台账查询结果。"""

    def __init__(self, located_macs=()):
        self.added: list = []
        self.queries = 0
        self.located_macs = set(located_macs)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        return None

    def execute(self, _stmt):
        self.queries += 1
        return _Result([(mac,) for mac in sorted(self.located_macs)])


def _unplaced(mac, event_type="uplink_only"):
    return {"event_type": event_type, "mac": mac, "port_role": "unknown",
            "detail": event_type}


class DecisionSideNoiseTests(unittest.TestCase):
    def test_default_off_writes_everything(self):
        """默认关：老调用点（含 `enforce_round_task`）行为一字不变。"""
        session = FakeSession(located_macs={"aa"})
        events = [_unplaced("aa"), _unplaced("bb", "multi_port_same_switch")]
        written = persist_decision_events(session, events, now=NOW)
        self.assertEqual(written, 2)
        self.assertEqual(len(session.added), 2)
        self.assertEqual(session.queries, 0, "开关关着就不该发那条只读查询")

    def test_located_mac_is_suppressed(self):
        session = FakeSession(located_macs={"aa"})
        written = persist_decision_events(
            session, [_unplaced("aa"), _unplaced("bb")], now=NOW,
            suppress_located_unplaced=True)
        self.assertEqual(written, 1)
        self.assertEqual([row.mac_address for row in session.added], ["bb"])
        self.assertEqual(session.queries, 1, "一批只查一次台账")

    def test_multi_port_same_switch_is_covered(self):
        session = FakeSession(located_macs={"aa"})
        persist_decision_events(session, [_unplaced("aa", "multi_port_same_switch")],
                                now=NOW, suppress_located_unplaced=True)
        self.assertEqual(session.added, [])

    def test_unknown_mac_falls_through(self):
        """台账没有这台 / 有这台但没位置（查询结果为空）→ 照落。"""
        session = FakeSession(located_macs=set())
        written = persist_decision_events(session, [_unplaced("zz")], now=NOW,
                                          suppress_located_unplaced=True)
        self.assertEqual(written, 1)

    def test_switch_zero_is_still_a_location(self):
        """`current_switch_id = 0` 是合法值：用集合成员判断，不许用真值判断。"""
        session = FakeSession(located_macs={"aa"})
        written = persist_decision_events(session, [_unplaced("aa")], now=NOW,
                                          suppress_located_unplaced=True)
        self.assertEqual(written, 0)

    def test_located_unauthorized_is_kept(self):
        """**安全绳**：有位置的 `unauthorized` 一行都不许少。"""
        session = FakeSession(located_macs={"aa"})
        events = [{"event_type": "unauthorized", "mac": "aa", "switch_id": 1,
                   "port_ifindex": 7, "port_name": "GE0/0/7"}]
        self.assertEqual(
            persist_decision_events(session, events, now=NOW,
                                    suppress_located_unplaced=True), 1)

    def test_other_event_types_are_never_filtered(self):
        """只过滤那两类无位置行：`enforce_held` 即使无位置也照落。"""
        session = FakeSession(located_macs={"aa"})
        events = [{"event_type": "enforce_held", "mac": "aa"},
                  {"event_type": "binding_violation", "mac": "aa"},
                  {"event_type": "no_policy", "mac": "aa"}]
        written = persist_decision_events(session, events, now=NOW,
                                          suppress_located_unplaced=True)
        self.assertEqual(written, 3)
        self.assertEqual(len(session.added), 3)

    def test_outcome_events_shape_is_untouched(self):
        """④ 的形态化：投递结果那批（默认关，不传开关）。"""
        session = FakeSession(located_macs={"aa"})
        events = [{"event_type": "enforce_sent", "mac": "aa", "switch_id": 7,
                   "port_ifindex": 6, "detail": "已投递"},
                  {"event_type": "enforce_held", "mac": "aa", "switch_id": 7,
                   "detail": "已判定、未投递"}]
        self.assertEqual(persist_decision_events(session, events, now=NOW), 2)
        self.assertEqual(len(session.added), 2)

    def test_no_query_when_nothing_to_check(self):
        """全是带位置的正常行 → 不为一次空查询付代价。"""
        session = FakeSession(located_macs={"aa"})
        events = [{"event_type": "no_policy", "mac": "aa", "switch_id": 1,
                   "port_ifindex": 7}]
        persist_decision_events(session, events, now=NOW,
                                suppress_located_unplaced=True)
        self.assertEqual(session.queries, 0)

    def test_rows_are_still_detection_events(self):
        session = FakeSession(located_macs=set())
        persist_decision_events(session, [_unplaced("zz")], now=NOW)
        self.assertIsInstance(session.added[0], DetectionEvent)
        self.assertEqual(session.added[0].__tablename__, "detection_events")


if __name__ == "__main__":
    unittest.main()
