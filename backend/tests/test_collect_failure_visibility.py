"""采集失败可观测性（2026-11-25 P1）：四条出口，缺一条就查不出「为什么失败」。

改动前失败现场在 `poll_switch` 里生成，然后**一路没有出口**：
`except Exception` 吞进 `skipped`（不打日志）、`_public()` 剥掉 `terminal`
（Celery 日志里成败同一个样）、`task_runs` 不存 reason（只能看到「失败了」）。
2026-11-25 有 17 台设备连续十几小时零成功采集，日志与 `task_runs` 都说不出原因。
"""

import json
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from netpulse import celery_app
from netpulse.collect_health import collect_failed_events
from netpulse.collect_worker import (
    FAIL_LOG_INTERVAL_SEC,
    _fail_log_fallback,
    _log_fetch_failure,
)
from netpulse.task_runs import record_poll

NOW = datetime(2026, 11, 25, 10, 42, 7)


class _Result:
    """`session.scalars()` 的最小替身：既要能 `.first()`，也要能被迭代。"""

    def __init__(self, items):
        self.items = list(items)

    def first(self):
        return self.items[0] if self.items else None

    def all(self):
        return list(self.items)

    def __iter__(self):
        return iter(self.items)


class FakeSession:
    """按查询顺序回：第 1 次「本小时已写过没有」，第 2 次「最近几轮的 status」。"""

    def __init__(self, existing=(), statuses=()):
        self.existing = list(existing)
        self.statuses = list(statuses)
        self.calls = 0

    def scalars(self, stmt):
        self.calls += 1
        return _Result(self.existing if self.calls == 1 else self.statuses)


class CollectFailedEventTests(unittest.TestCase):
    def test_failed_round_writes_one_event_with_reason(self):
        session = FakeSession(statuses=["ok"])
        events = collect_failed_events(
            session, 320, terminal="drop", reason="not_ready",
            detail="ssh banner timeout", now=NOW)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["event_type"], "collect_failed")
        self.assertEqual(event["severity"], "warning")
        self.assertEqual(event["switch_id"], 320,
                         "必须带 switch_id：这是有位置的告警，不进「未定位」档")
        self.assertIn("terminal=drop", event["detail"])
        self.assertIn("reason=not_ready", event["detail"])
        self.assertIn("ssh banner timeout", event["detail"])

    def test_same_hour_second_failure_writes_nothing(self):
        """每台每小时一条——不这么限，一台僵死台一天 576 条把告警页刷满。"""
        session = FakeSession(existing=[1])
        self.assertEqual(collect_failed_events(
            session, 320, terminal="drop", reason="x", now=NOW), [])
        self.assertEqual(session.calls, 1, "已写过时不该再查连续失败轮数")

    def test_success_and_unconfigured_write_nothing(self):
        for terminal in ("success", "unconfigured"):
            session = FakeSession()
            self.assertEqual(collect_failed_events(
                session, 320, terminal=terminal, now=NOW), [],
                f"{terminal} 不是「采集失败」")
            self.assertEqual(session.calls, 0)

    def test_streak_counts_previous_failures(self):
        """连续失败轮数只在真要写事件时查一次，且遇到 ok 就停。"""
        session = FakeSession(statuses=["drop", "drop", "timeout", "ok", "drop"])
        event = collect_failed_events(
            session, 320, terminal="drop", reason="snmp_timeout", now=NOW)[0]
        self.assertIn("此前连续失败 3 轮", event["detail"],
                      "「刚坏一次」与「坏了两小时」必须分得开")

    def test_event_survives_streak_query_failure(self):
        """读不到轮次就不印轮次，但**事件本身不许丢**。"""
        class Boom(FakeSession):
            def scalars(self, stmt):
                self.calls += 1
                if self.calls == 1:
                    return _Result([])
                raise RuntimeError("dm down")

        event = collect_failed_events(
            Boom(), 320, terminal="drop", reason="x", now=NOW)[0]
        self.assertNotIn("连续失败", event["detail"])
        self.assertEqual(event["event_type"], "collect_failed")


class RecordPollCarriesSkippedTests(unittest.TestCase):
    def test_message_keeps_skipped(self):
        class Session:
            def __init__(self):
                self.rows = []

            def add(self, row):
                self.rows.append(row)

            def flush(self):
                pass

        session = Session()
        result = {"terminal": "drop", "poll_seq": 5,
                  "skipped": {320: {"terminal": "drop", "reason": "not_ready",
                                    "detail": "ssh banner timeout"}}}
        record_poll(session, switch_id=320, started_at=NOW, finished_at=NOW,
                    result=result)
        message = json.loads(session.rows[0].message)
        self.assertEqual(message["skipped"]["320"]["reason"], "not_ready")
        self.assertEqual(session.rows[0].status, "drop")

    def test_success_round_has_no_skipped(self):
        """成功时不要塞一个空 dict 进去——那会让「没有 skipped」与
        「skipped 是空的」在库里长得一样。"""
        class Session:
            def __init__(self):
                self.rows = []

            def add(self, row):
                self.rows.append(row)

            def flush(self):
                pass

        session = Session()
        record_poll(session, switch_id=320, started_at=NOW, finished_at=NOW,
                    result={"terminal": "success", "skipped": {}})
        self.assertIsNone(json.loads(session.rows[0].message)["skipped"])


class PublicResultTests(unittest.TestCase):
    def test_public_distinguishes_success_from_failure(self):
        ok = celery_app._public({"dispatched": True, "reason": "dispatched",
                                 "terminal": "success"})
        bad = celery_app._public({"dispatched": True, "reason": "dispatched",
                                  "terminal": "unreachable"})
        self.assertEqual(ok["terminal"], "success")
        self.assertEqual(bad["terminal"], "unreachable")
        # `reason` 是派发语义，两者相同——所以只靠它是看不出成败的
        self.assertEqual(ok["reason"], bad["reason"])


class FailureLogThrottleTests(unittest.TestCase):
    def setUp(self):
        _fail_log_fallback.clear()

    def tearDown(self):
        _fail_log_fallback.clear()

    @staticmethod
    def _switch():
        return SimpleNamespace(id=2797, ip_address="10.0.0.1")

    def test_redis_nx_throttles_second_call(self):
        calls = []

        class Client:
            def set(self, key, value, nx=False, ex=None):
                calls.append((key, ex))
                return True if len(calls) == 1 else None

        with mock.patch("netpulse.collect_worker.log") as log:
            first = _log_fetch_failure(Client(), self._switch(), "drop",
                                       {"reason": "not_ready", "detail": "x"})
            second = _log_fetch_failure(Client(), self._switch(), "drop",
                                        {"reason": "not_ready", "detail": "x"})
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(log.warning.call_count, 1, "10 分钟内只留一条")
        self.assertEqual(calls[0][1], FAIL_LOG_INTERVAL_SEC)

    def test_different_terminal_has_its_own_window(self):
        """`drop` 与 `unreachable` 是两件事，各自限频，不许互相吞。"""
        keys = []

        class Client:
            def set(self, key, value, nx=False, ex=None):
                keys.append(key)
                return True

        with mock.patch("netpulse.collect_worker.log"):
            _log_fetch_failure(Client(), self._switch(), "drop", {})
            _log_fetch_failure(Client(), self._switch(), "unreachable", {})
        self.assertNotEqual(keys[0], keys[1])

    def test_redis_broken_falls_back_to_memory(self):
        """限频器自己坏了**不许退回静默**——可观测性优先于日志整洁。"""
        class Client:
            def set(self, key, value, nx=False, ex=None):
                raise RuntimeError("redis down")

        with mock.patch("netpulse.collect_worker.log") as log:
            first = _log_fetch_failure(Client(), self._switch(), "drop", {})
            second = _log_fetch_failure(Client(), self._switch(), "drop", {})
        self.assertTrue(first)
        self.assertFalse(second, "进程内兜底也要限频")
        self.assertEqual(log.warning.call_count, 1)

    def test_no_client_still_logs(self):
        with mock.patch("netpulse.collect_worker.log") as log:
            self.assertTrue(_log_fetch_failure(None, self._switch(), "drop", {}))
        self.assertEqual(log.warning.call_count, 1)


if __name__ == "__main__":
    unittest.main()
