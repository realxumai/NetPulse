"""锚定排程（2026-11-03）：due / urge / inflight 三键与 `tick()` 的接线。

为什么单独一个文件：`FakeRedis`（`test_collect_beat.py`）只会解读 per-host 锁那两条
Lua；这里的 Lua 有 4 个键、返回数组，且**要能验证原子性**——20 个并发 claim
只能有一个成交。用「按脚本内容分发 + 模块锁」的假实现，比引一个真 Redis 稳。

钉住的四件事：
① `claim` 的返回码**必须互不相同**（0 在跑 / −1 锁忙 / −2 没到点 / 1 / 2）；
② `finish` 的下一轮 = **起始 + max(P, 轮长)**，即间隔恒 ≥ P——这是所有
   `ceil(300/P)+1`、`window/P` 判据不用重算的前提；
③ `inflight` 的 TTL **必须等于轮次租约**（实测轮长上界 517.9 秒；用 60 秒会让
   `finish` 的 token 比对失效，due 不更新 → 锁一放开就立刻重跑，P 下限被击穿）；
④ 轮中途来的 urge 在 `finish` 时生效；锁忙时 `abort` 要把被消费的 urge 还回去。
"""

from __future__ import annotations

import threading
import unittest

from netpulse.collect_schedule import (
    COLLECT_WATCHDOG_SEC,
    DUE_KEY,
    INFLIGHT_KEY,
    URGE_KEY,
    Claim,
    CollectScheduler,
    request_urge,
)
from netpulse.host_lock import ROUND_LOCK_KEY


class FakeRedis:
    """按脚本内容分发的假 Redis。**eval 整体加锁**，模拟 Redis 的单线程原子性。"""

    def __init__(self):
        self.store: dict[str, str] = {}
        self.expiry: dict[str, int] = {}
        self.guard = threading.Lock()

    # ---- 基础命令 -------------------------------------------------------
    def get(self, key):
        return self.store.get(key)

    def mget(self, *keys):
        return [self.store.get(key) for key in keys]

    def set(self, key, value, nx=False, ex=None):
        with self.guard:
            if nx and key in self.store:
                return False
            self.store[key] = str(value)
            if ex:
                self.expiry[key] = int(ex)
            return True

    def delete(self, key):
        self.store.pop(key, None)
        self.expiry.pop(key, None)

    def expire(self, key, ttl):
        self.expiry[key] = int(ttl)
        return True

    def pipeline(self):
        return _Pipe(self)

    # ---- eval -----------------------------------------------------------
    def eval(self, script, numkeys, *args):
        keys = list(args[:numkeys])
        argv = list(args[numkeys:])
        with self.guard:
            if "return -2" in script:                      # _CLAIM_LUA
                return self._claim(keys, argv)
            if "local matched" in script:                  # _FINISH_LUA
                return self._finish(keys, argv)
            if "'NX'" in script:                           # _ABORT_LUA
                return self._abort(keys, argv)
        raise AssertionError(f"未知脚本：{script[:40]!r}")

    def _claim(self, keys, argv):
        due_key, urge_key, inflight_key, round_lock_key = keys
        if inflight_key in self.store:
            return 0
        if round_lock_key in self.store:
            return -1
        urged = urge_key in self.store
        due = self.store.get(due_key)
        if due is not None and float(due) > float(argv[0]) and not urged:
            return -2
        if urged:
            self.delete(urge_key)
        self.store[inflight_key] = str(argv[1])
        self.expiry[inflight_key] = int(argv[2])
        return 2 if urged else 1

    def _finish(self, keys, argv):
        due_key, urge_key, inflight_key, heartbeat_key = keys
        token, next_at, now = str(argv[0]), float(argv[1]), float(argv[2])
        matched = self.store.get(inflight_key) == token
        if matched:
            self.delete(inflight_key)
        urged_late = 0
        if matched and urge_key in self.store:
            self.delete(urge_key)
            next_at = now
            urged_late = 1
        self.store[due_key] = repr(next_at)
        self.store[heartbeat_key] = repr(now)
        self.expiry[heartbeat_key] = int(argv[3])
        return [1 if matched else 0, repr(next_at), urged_late]

    def _abort(self, keys, argv):
        urge_key, inflight_key = keys
        if self.store.get(inflight_key) != str(argv[0]):
            return 0
        self.delete(inflight_key)
        if urge_key not in self.store:
            self.store[urge_key] = "1"
            self.expiry[urge_key] = int(argv[1])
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
                self.redis.store[op[1]] = str(int(self.redis.store.get(op[1], "0")) + 1)
            else:
                self.redis.expiry[op[1]] = int(op[2])


class _Clock:
    """可拨的墙钟与单调钟。"""

    def __init__(self, wall=1000.0, mono=0.0):
        self.wall = wall
        self.mono = mono

    def now(self):
        return self.wall

    def tick(self, seconds):
        self.wall += seconds
        self.mono += seconds


def scheduler(redis, clock=None):
    clock = clock or _Clock()
    return CollectScheduler(redis, clock=clock.now, monotonic=lambda: clock.mono)


class ClaimTests(unittest.TestCase):
    def test_bootstrap_without_due_grants_immediately(self):
        """首次部署没有 `due` 键 = **立即**，不是「等 P」。"""
        redis = FakeRedis()
        claim = scheduler(redis).claim(period_sec=150, lease_sec=600)
        self.assertEqual(claim.code, 1)
        self.assertTrue(claim.granted)
        self.assertEqual(redis.expiry[INFLIGHT_KEY], 600)

    def test_not_due_and_urge(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        redis.store[DUE_KEY] = "2000"
        self.assertEqual(sched.claim(period_sec=150, lease_sec=600).code, -2)
        request_urge(redis, ttl_sec=300)
        claim = sched.claim(period_sec=150, lease_sec=600)
        self.assertEqual(claim.code, 2)
        self.assertTrue(claim.urged)
        self.assertNotIn(URGE_KEY, redis.store, "urge 只能被消费一次")

    def test_inflight_beats_due(self):
        """抢到但还没开始跑的那几秒，不能让第二个 tick 再抢一次。"""
        redis = FakeRedis()
        sched = scheduler(redis)
        self.assertEqual(sched.claim(period_sec=150, lease_sec=600).code, 1)
        self.assertEqual(sched.claim(period_sec=150, lease_sec=600).code, 0)

    def test_round_lock_busy_does_not_consume_urge(self):
        """轮次锁被占时返回 −1 且**不消费 urge**——否则催采被吞。"""
        redis = FakeRedis()
        sched = scheduler(redis)
        request_urge(redis, ttl_sec=300)
        redis.store[ROUND_LOCK_KEY] = "someone"
        self.assertEqual(sched.claim(period_sec=150, lease_sec=600).code, -1)
        self.assertIn(URGE_KEY, redis.store)

    def test_twenty_concurrent_claims_grant_exactly_one(self):
        """看门狗 10 秒一跳 × 两个 worker 进程：并发下只能有一个成交。"""
        redis = FakeRedis()
        sched = scheduler(redis)
        results: list[int] = []
        barrier = threading.Barrier(20)

        def worker():
            barrier.wait()
            results.append(sched.claim(period_sec=150, lease_sec=600).code)

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(results.count(1) + results.count(2), 1)
        self.assertTrue(all(code in (0, 1) for code in results))
        self.assertEqual(redis.expiry[INFLIGHT_KEY], 600,
                         "inflight TTL 必须是租约（小于轮长会让 finish 失效）")


class FinishTests(unittest.TestCase):
    def test_short_round_keeps_period_spacing(self):
        """轮长 < P：下一轮 = 起始 + P（间隔恰好 P）。"""
        redis = FakeRedis()
        clock = _Clock(wall=1000.0, mono=0.0)
        sched = scheduler(redis, clock)
        claim = sched.claim(period_sec=150, lease_sec=600)
        clock.tick(40)
        info = sched.finish(claim, period_sec=150)
        self.assertAlmostEqual(info["round_length_sec"], 40, places=3)
        self.assertAlmostEqual(info["gap_sec"], 110, places=3)
        self.assertAlmostEqual(float(redis.store[DUE_KEY]), 1150, places=3)

    def test_long_round_runs_back_to_back_without_two_p_quantization(self):
        """轮长 > P：**跑完即投**（原来被钉在 2×P 的空档消失）。"""
        redis = FakeRedis()
        clock = _Clock(wall=1000.0, mono=0.0)
        sched = scheduler(redis, clock)
        claim = sched.claim(period_sec=150, lease_sec=900)
        clock.tick(230)
        info = sched.finish(claim, period_sec=150)
        self.assertAlmostEqual(info["gap_sec"], 0, places=3)
        self.assertAlmostEqual(float(redis.store[DUE_KEY]), 1230, places=3)
        # 不变量：间隔恒 ≥ P ⇒ 既有判据（ceil(300/P)+1、window/P）不用重算。
        self.assertGreaterEqual(info["round_length_sec"] + info["gap_sec"], 150)

    def test_finish_still_writes_due_when_inflight_expired(self):
        """**长轮把 inflight 熬过期了也要写 due**：留一个过期值会让锁一放开就重跑。"""
        redis = FakeRedis()
        clock = _Clock(wall=1000.0, mono=0.0)
        sched = scheduler(redis, clock)
        claim = sched.claim(period_sec=150, lease_sec=600)
        redis.delete(INFLIGHT_KEY)          # 模拟 TTL 先于轮长到期
        clock.tick(600)
        info = sched.finish(claim, period_sec=150)
        self.assertFalse(info["inflight_matched"])
        self.assertAlmostEqual(float(redis.store[DUE_KEY]), 1600, places=3)

    def test_urge_during_round_triggers_immediate_next(self):
        """轮中途点的催采在结算时生效：下一轮 gap=0。"""
        redis = FakeRedis()
        clock = _Clock(wall=1000.0, mono=0.0)
        sched = scheduler(redis, clock)
        claim = sched.claim(period_sec=150, lease_sec=600)
        clock.tick(30)
        request_urge(redis, ttl_sec=300)
        info = sched.finish(claim, period_sec=150)
        self.assertTrue(info["urged"])
        self.assertAlmostEqual(info["gap_sec"], 0, places=3)

    def test_abort_restores_the_urge(self):
        """抢到但锁没拿到：urge 还回去，inflight 清掉。"""
        redis = FakeRedis()
        sched = scheduler(redis)
        request_urge(redis, ttl_sec=300)
        claim = sched.claim(period_sec=150, lease_sec=600)
        self.assertEqual(claim.code, 2)
        sched.abort(claim, lease_sec=600)
        self.assertNotIn(INFLIGHT_KEY, redis.store)
        self.assertIn(URGE_KEY, redis.store)


class StateTests(unittest.TestCase):
    def test_state_reports_due_and_watchdog(self):
        redis = FakeRedis()
        clock = _Clock(wall=1000.0)
        sched = scheduler(redis, clock)
        redis.store[DUE_KEY] = "1060"
        data = sched.state()
        self.assertAlmostEqual(data["due_in_sec"], 60, places=1)
        self.assertEqual(data["watchdog_sec"], COLLECT_WATCHDOG_SEC)
        self.assertFalse(data["inflight"])

    def test_state_and_precheck_degrade_on_redis_failure(self):
        class Broken:
            def mget(self, *keys):
                raise ConnectionError("down")

            def get(self, key):
                raise ConnectionError("down")

        sched = CollectScheduler(Broken())
        self.assertIsNone(sched.precheck())
        data = sched.state()
        self.assertIsNone(data["due_at"])
        self.assertIsNone(data["inflight"])

    def test_request_urge_coalesces(self):
        redis = FakeRedis()
        first = request_urge(redis, ttl_sec=300)
        second = request_urge(redis, ttl_sec=300)
        self.assertFalse(first["coalesced"])
        self.assertTrue(second["coalesced"])
        self.assertEqual(redis.expiry[URGE_KEY], 300)
