"""trap 探测请求队列（2026-11-19 P4）。**不连接 Redis。**"""

from __future__ import annotations

import unittest
from unittest import mock

from netpulse import trap_probe


class FakeRedis:
    def __init__(self):
        self.zsets: dict[str, dict[str, float]] = {}
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.fail = False

    def _check(self):
        if self.fail:
            raise RuntimeError("redis down")

    def set(self, key, value, nx=False, ex=None):
        self._check()
        if nx and key in self.strings:
            return False
        self.strings[key] = str(value)
        return True

    def zadd(self, key, mapping):
        self._check()
        self.zsets.setdefault(key, {}).update(
            {str(member): float(score) for member, score in mapping.items()})
        return 1

    def zrangebyscore(self, key, minimum, maximum, withscores=False):
        self._check()
        lo = float("-inf") if minimum == "-inf" else float(minimum)
        hi = float("inf") if maximum == "+inf" else float(maximum)
        rows = sorted((score, member) for member, score
                      in self.zsets.get(key, {}).items() if lo <= score <= hi)
        return [(member, score) for score, member in rows] \
            if withscores else [member for _, member in rows]

    def zcount(self, key, minimum, maximum):
        return len(self.zrangebyscore(key, minimum, maximum))

    def zremrangebyscore(self, key, minimum, maximum):
        self._check()
        lo = float("-inf") if minimum == "-inf" else float(minimum)
        hi = float("inf") if maximum == "+inf" else float(maximum)
        zset = self.zsets.get(key, {})
        drop = [m for m, score in zset.items() if lo <= score <= hi]
        for member in drop:
            zset.pop(member)
        return len(drop)

    def zrem(self, key, member):
        return int(self.zsets.get(key, {}).pop(str(member), None) is not None)

    def sadd(self, key, member):
        self.sets.setdefault(key, set()).add(str(member))
        return 1

    def srem(self, key, member):
        return int(self.sets.get(key, set()).discard(str(member)) is None)

    def sismember(self, key, member):
        return int(str(member) in self.sets.get(key, set()))


class RequestTests(unittest.TestCase):
    def test_disabled_by_default_writes_nothing(self):
        redis = FakeRedis()
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertFalse(trap_probe.enabled())
            self.assertFalse(trap_probe.request(redis, 7, now=1000.0))
        self.assertEqual(redis.zsets, {})

    def test_enabled_writes_one_expiring_request_per_coalesce_window(self):
        redis = FakeRedis()
        with mock.patch.dict("os.environ", {"TRAP_TRIGGERED_PROBE": "1"}):
            self.assertTrue(trap_probe.request(redis, 7, now=1000.0))
            self.assertFalse(trap_probe.request(redis, 7, now=1005.0))
        self.assertEqual(redis.zsets[trap_probe.PROBE_KEY],
                         {"7": 1000.0 + trap_probe.PROBE_TTL_SEC})

    def test_redis_failure_is_fail_close(self):
        redis = FakeRedis()
        redis.fail = True
        with mock.patch.dict("os.environ", {"TRAP_TRIGGERED_PROBE": "1"}):
            self.assertFalse(trap_probe.request(redis, 7, now=1000.0))

    def test_expired_requests_are_dropped_and_depth_ignores_them(self):
        redis = FakeRedis()
        redis.zadd(trap_probe.PROBE_KEY, {"7": 1005.0, "8": 1040.0})
        self.assertEqual(trap_probe.pending(redis, now=1000.0),
                         [(7, 1005.0), (8, 1040.0)])
        self.assertEqual(trap_probe.depth(redis, now=1000.0), 2)
        self.assertEqual(trap_probe.drop_expired(redis, now=1030.0), 1)
        self.assertEqual(trap_probe.depth(redis, now=1030.0), 1)

    def test_depth_returns_none_when_redis_unavailable(self):
        redis = FakeRedis()
        redis.fail = True
        self.assertIsNone(trap_probe.depth(redis, now=1000.0))


class EnabledCouplingTests(unittest.TestCase):
    """2026-11-20 用户要求：准入开着时，Trap 加速不该还要另开一个开关。"""

    def test_follows_enforce_mode_when_unset(self):
        for mode in ("dry_run", "apply"):
            with mock.patch.dict("os.environ", {"ENFORCE_MODE": mode}, clear=True):
                self.assertTrue(trap_probe.enabled(), mode)
        for mode in ("off", "", "bogus"):
            with mock.patch.dict("os.environ", {"ENFORCE_MODE": mode}, clear=True):
                self.assertFalse(trap_probe.enabled(), mode)
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertFalse(trap_probe.enabled())

    def test_explicit_value_wins_both_directions(self):
        with mock.patch.dict("os.environ",
                             {"ENFORCE_MODE": "apply", "TRAP_TRIGGERED_PROBE": "0"},
                             clear=True):
            self.assertFalse(trap_probe.enabled(), "显式 0 必须能单独关掉")
        with mock.patch.dict("os.environ",
                             {"ENFORCE_MODE": "off", "TRAP_TRIGGERED_PROBE": "1"},
                             clear=True):
            self.assertTrue(trap_probe.enabled(), "显式 1 不依赖准入模式")


class IsolateSetTests(unittest.TestCase):
    def test_mark_clear_and_read(self):
        redis = FakeRedis()
        self.assertFalse(trap_probe.is_isolated(redis, 111, 13))
        self.assertTrue(trap_probe.mark_isolated(redis, 111, 13))
        self.assertTrue(trap_probe.is_isolated(redis, 111, 13))
        self.assertTrue(trap_probe.clear_isolated(redis, 111, 13))
        self.assertFalse(trap_probe.is_isolated(redis, 111, 13))

    def test_unreadable_set_does_not_exempt(self):
        redis = FakeRedis()
        redis.fail = True
        self.assertFalse(trap_probe.is_isolated(redis, 111, 13))


if __name__ == "__main__":
    unittest.main()
