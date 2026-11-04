"""逐设备排程（2026-11-03）：due ZSET / inflight / urge / 回收。

旧版测的是"一个全局轮次流"；整轮取消后，这一版钉四件事：
① 每台自己的 due 与 inflight 互不干扰；② `finish` 排的是 `起始 + max(P, 耗时)`；
③ 催采只提前一次、且不重写各台的锚点；④ 崩溃留下的 inflight 会被回收。
"""

from __future__ import annotations

import threading
import unittest

from netpulse.collect_schedule import (
    COLLECT_WATCHDOG_SEC,
    DUE_KEY,
    INFLIGHT_EXP_KEY,
    INFLIGHT_KEY,
    URGE_KEY,
    Scheduler,
    request_urge,
)


class FakeRedis:
    """只实现排程用到的命令；`eval` 按脚本内容分发（真 Lua 在 Redis 里跑）。"""

    def __init__(self):
        self.zsets: dict[str, dict[str, float]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.strings: dict[str, str] = {}
        self.expiry: dict[str, int] = {}
        self.guard = threading.Lock()

    # zset
    def zadd(self, key, mapping, nx=False, xx=False):
        with self.guard:
            zset = self.zsets.setdefault(key, {})
            added = 0
            for member, score in mapping.items():
                if nx and member in zset:
                    continue
                if xx and member not in zset:
                    continue
                if member not in zset:
                    added += 1
                zset[str(member)] = float(score)
            return added

    def zcard(self, key):
        return len(self.zsets.get(key, {}))

    def zrem(self, key, member):
        return int(self.zsets.get(key, {}).pop(str(member), None) is not None)

    def zrangebyscore(self, key, minimum, maximum, start=0, num=None,
                      withscores=False):
        lo = float("-inf") if minimum == "-inf" else float(minimum)
        hi = float("inf") if maximum == "+inf" else float(maximum)
        rows = sorted(((float(score), member)
                       for member, score in self.zsets.get(key, {}).items()
                       if lo <= float(score) <= hi))
        if num is not None:
            rows = rows[int(start):int(start) + int(num)]
        return [(member, score) for score, member in rows] if withscores else \
            [member for _, member in rows]

    def zcount(self, key, minimum, maximum):
        return len(self.zrangebyscore(key, minimum, maximum))

    def zrange(self, key, start, end, withscores=False):
        rows = sorted((float(score), member)
                      for member, score in self.zsets.get(key, {}).items())
        items = rows[start:end + 1 if end >= 0 else None]
        return [(member, score) for score, member in items] if withscores else \
            [member for _, member in items]

    # hash
    def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[str(field)] = str(value)
        return 1

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(str(field))

    def hexists(self, key, field):
        return int(str(field) in self.hashes.get(key, {}))

    def hdel(self, key, field):
        return int(self.hashes.get(key, {}).pop(str(field), None) is not None)

    def hlen(self, key):
        return len(self.hashes.get(key, {}))

    def hkeys(self, key):
        return list(self.hashes.get(key, {}).keys())

    # string
    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.strings:
            return False
        self.strings[key] = str(value)
        if ex:
            self.expiry[key] = int(ex)
        return True

    def get(self, key):
        return self.strings.get(key)

    def expire(self, key, ttl):
        self.expiry[key] = int(ttl)
        return True

    def pipeline(self):
        return _Pipe(self)

    # eval
    def eval(self, script, numkeys, *args):
        keys = list(args[:numkeys])
        argv = list(args[numkeys:])
        with self.guard:
            if "return -3" in script:
                return self._claim(keys, argv)
            if "return {0, '', 0}" in script:
                return self._finish(keys, argv)
            if "'HDEL', KEYS[2]" in script:
                return self._abort(keys, argv)
        raise AssertionError(f"未知脚本：{script[:40]!r}")

    def _claim(self, keys, argv):
        due_key, urge_key, inflight_key, exp_key = keys
        sid, now, token, lease = str(argv[0]), float(argv[1]), str(argv[2]), float(argv[3])
        if sid in self.hashes.get(inflight_key, {}):
            return 0
        score = self.zsets.get(due_key, {}).get(sid)
        urge = self.strings.get(urge_key)
        effective = score
        if urge is not None:
            urge_at = float(urge)
            effective = urge_at if effective is None or urge_at < effective else effective
        if effective is None:
            return -3
        if effective > now:
            return -2
        self.hashes.setdefault(inflight_key, {})[sid] = \
            f"{token}|{now}|{now + lease}"
        self.zsets.setdefault(exp_key, {})[sid] = now + lease
        return 1

    def _finish(self, keys, argv):
        due_key, urge_key, inflight_key, exp_key, heartbeat_key = keys
        sid, token, next_at, now, hb_ttl = (
            str(argv[0]), str(argv[1]), float(argv[2]), float(argv[3]), int(argv[4]))
        current = self.hashes.get(inflight_key, {}).get(sid)
        if not current or not current.startswith(token + "|"):
            return [0, "", 0]
        del self.hashes[inflight_key][sid]
        self.zsets.get(exp_key, {}).pop(sid, None)
        urged = 0
        if urge_key in self.strings:
            urged = 1
            next_at = now
        self.zsets.setdefault(due_key, {})[sid] = next_at
        self.strings[heartbeat_key] = str(now)
        self.expiry[heartbeat_key] = hb_ttl
        return [1, str(next_at), urged]

    def _abort(self, keys, argv):
        due_key, inflight_key, exp_key = keys
        sid, token = str(argv[0]), str(argv[1])
        current = self.hashes.get(inflight_key, {}).get(sid)
        if not current or not current.startswith(token + "|"):
            return 0
        del self.hashes[inflight_key][sid]
        self.zsets.get(exp_key, {}).pop(sid, None)
        return 1


class _Pipe:
    def __init__(self, redis):
        self.redis = redis
        self.ops = []

    def incr(self, key):
        self.ops.append(("incr", key))
        return self

    def expire(self, key, ttl):
        self.ops.append(("expire", key, ttl))
        return self

    def execute(self):
        for op in self.ops:
            if op[0] == "incr":
                self.redis.strings[op[1]] = str(
                    int(self.redis.strings.get(op[1], "0")) + 1)
            else:
                self.redis.expiry[op[1]] = int(op[2])


class _Clock:
    def __init__(self, wall=1000.0, mono=0.0):
        self.wall = wall
        self.mono = mono

    def now(self):
        return self.wall

    def wait(self, seconds):
        self.wall += seconds
        self.mono += seconds


class BytesRedis(FakeRedis):
    """模拟真实客户端：`redis_client()` 没开 `decode_responses`，读接口返回 bytes。

    2026-11-03 的掉台事故就是被 FakeRedis 的 str 返回值掩盖的：`str(b'2822')`
    得到 `b'2822'` 字面量，`hget` 查不到、`zrem` 删不掉，reap 静默空转。
    """

    def zrangebyscore(self, *args, **kwargs):
        rows = super().zrangebyscore(*args, **kwargs)
        if kwargs.get("withscores"):
            return [(member.encode(), score) for member, score in rows]
        return [member.encode() for member in rows]

    def hget(self, key, field):
        value = super().hget(key, field)
        return value.encode() if value is not None else None


def scheduler(redis, clock=None):
    clock = clock or _Clock()
    return Scheduler(redis, clock=clock.now, monotonic=lambda: clock.mono)


class SeedTests(unittest.TestCase):
    def test_seed_only_adds_missing_and_jitters(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        self.assertEqual(sched.seed([1, 2, 3], period_sec=150), 3)
        first = dict(redis.zsets[DUE_KEY])
        self.assertEqual(sched.seed([1, 2, 3], period_sec=150), 0)
        self.assertEqual(redis.zsets[DUE_KEY], first, "已排过的不许被重掷")
        for sid, score in first.items():
            self.assertGreaterEqual(score, 1000.0)
            self.assertLessEqual(score, 1150.0)


class ClaimTests(unittest.TestCase):
    def test_not_due_is_rejected(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        redis.zadd(DUE_KEY, {"7": 2000})
        self.assertIsNone(sched.claim(7, lease_sec=300))

    def test_granted_then_inflight_blocks_second_claim(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        redis.zadd(DUE_KEY, {"7": 900})
        claim = sched.claim(7, lease_sec=300)
        self.assertIsNotNone(claim)
        self.assertIsNone(sched.claim(7, lease_sec=300))
        self.assertIn(str(7), redis.hashes[INFLIGHT_KEY])
        self.assertAlmostEqual(redis.zsets[INFLIGHT_EXP_KEY]["7"], 1300, places=3)

    def test_unscheduled_device_is_rejected(self):
        redis = FakeRedis()
        self.assertIsNone(scheduler(redis).claim(9, lease_sec=300))

    def test_urge_makes_everything_due_once(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        redis.zadd(DUE_KEY, {"7": 5000})
        self.assertIsNone(sched.claim(7, lease_sec=300))
        # 用假时钟里的 epoch 写 urge（真 `request_urge` 用 wall clock，两者不可混）。
        redis.strings[URGE_KEY] = "900"
        self.assertIsNotNone(sched.claim(7, lease_sec=300))


class FinishTests(unittest.TestCase):
    def test_short_poll_keeps_period(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 900})
        claim = sched.claim(1, lease_sec=300)
        clock.wait(40)
        info = sched.finish(claim, period_sec=150)
        self.assertAlmostEqual(info["poll_length_sec"], 40, places=3)
        self.assertAlmostEqual(info["interval_sec"], 150, places=3)
        self.assertAlmostEqual(redis.zsets[DUE_KEY]["1"], 1150, places=3)

    def test_slow_poll_does_not_wait_for_others(self):
        """一台 400 秒的轮询只把**它自己**的下一轮推后。"""
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 900, "2": 950})
        clock.wait(60)
        claim = sched.claim(1, lease_sec=600)
        clock.wait(400)
        info = sched.finish(claim, period_sec=150)
        self.assertAlmostEqual(info["interval_sec"], 400, places=3)
        self.assertAlmostEqual(redis.zsets[DUE_KEY]["1"], 1060 + 400, places=3)
        self.assertAlmostEqual(redis.zsets[DUE_KEY]["2"], 950, places=3,
                               msg="另一台设备的 due 不能被拖慢")

    def test_urge_during_poll_brings_next_poll_forward(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 900})
        claim = sched.claim(1, lease_sec=300)
        clock.wait(30)
        request_urge(redis, ttl_sec=300)
        info = sched.finish(claim, period_sec=150)
        self.assertTrue(info["urged"])
        self.assertAlmostEqual(redis.zsets[DUE_KEY]["1"], clock.wall, places=3)

    def test_token_mismatch_does_not_reschedule(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        redis.zadd(DUE_KEY, {"1": 900})
        claim = sched.claim(1, lease_sec=300)
        redis.hashes[INFLIGHT_KEY]["1"] = "someone-else|1|2"
        info = sched.finish(claim, period_sec=150)
        self.assertFalse(info["inflight_matched"])
        # 不清 due、也不推进：另一个持有者还在跑，这一跳什么都没做。
        self.assertAlmostEqual(redis.zsets[DUE_KEY]["1"], 900, places=3)

    def test_abort_returns_the_device_to_due(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        redis.zadd(DUE_KEY, {"1": 900})
        claim = sched.claim(1, lease_sec=300)
        sched.abort(claim)
        self.assertNotIn(str(1), redis.hashes[INFLIGHT_KEY])
        self.assertIsNotNone(sched.claim(1, lease_sec=300))


class ReapTests(unittest.TestCase):
    def test_expired_inflight_is_recovered(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 900})
        claim = sched.claim(1, lease_sec=300)
        clock.wait(301)
        self.assertEqual(sched.reap(), [1])
        self.assertNotIn(str(1), redis.hashes[INFLIGHT_KEY])
        self.assertAlmostEqual(redis.zsets[DUE_KEY]["1"], 1301, places=3)

    def test_live_inflight_is_not_reaped(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        redis.zadd(DUE_KEY, {"1": 900})
        sched.claim(1, lease_sec=300)
        self.assertEqual(sched.reap(), [])

    def test_expired_inflight_is_recovered_with_bytes_client(self):
        """真实 Redis 返回 bytes：回收必须能解码，否则这台永久掉出轮询。"""
        redis = BytesRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 900})
        claim = sched.claim(1, lease_sec=300)
        clock.wait(301)
        self.assertEqual(sched.reap(), [1])
        self.assertNotIn(str(1), redis.hashes[INFLIGHT_KEY])
        self.assertNotIn(str(1), redis.zsets.get(INFLIGHT_EXP_KEY, {}))
        self.assertAlmostEqual(redis.zsets[DUE_KEY]["1"], 1301, places=3)


class StateTests(unittest.TestCase):
    def test_state_reports_due_and_heartbeat(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 900, "2": 1200})
        sched.heartbeat()
        state = sched.state()
        self.assertEqual(state["due_total"], 2)
        self.assertEqual(state["overdue"], 1)
        self.assertAlmostEqual(state["oldest_overdue_sec"], 100, places=1)
        self.assertEqual(state["watchdog_sec"], COLLECT_WATCHDOG_SEC)
        self.assertAlmostEqual(state["heartbeat_age_sec"], 0, places=1)

    def test_urge_coalesces(self):
        redis = FakeRedis()
        first = request_urge(redis, ttl_sec=300)
        second = request_urge(redis, ttl_sec=300)
        self.assertFalse(first["coalesced"])
        self.assertTrue(second["coalesced"])
