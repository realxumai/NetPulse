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
    HEARTBEAT_KEY,
    INFLIGHT_EXP_KEY,
    INFLIGHT_KEY,
    URGE_KEY,
    URGE_SEEN_KEY,
    Scheduler,
    request_urge,
)


class FakeRedis:
    """只实现排程用到的命令；`eval` 按脚本内容分发（真 Lua 在 Redis 里跑）。"""

    def __init__(self):
        self.zsets: dict[str, dict[str, float]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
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

    def zremrangebyscore(self, key, minimum, maximum):
        lo = float("-inf") if minimum == "-inf" else float(minimum)
        hi = float("inf") if maximum == "+inf" else float(maximum)
        zset = self.zsets.get(key, {})
        drop = [m for m, score in zset.items() if lo <= float(score) <= hi]
        for member in drop:
            zset.pop(member, None)
        return len(drop)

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

    def delete(self, key):
        self.strings.pop(key, None)
        self.sets.pop(key, None)
        self.expiry.pop(key, None)
        return 1

    def sadd(self, key, member):
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.add(str(member))
        return len(bucket) - before

    def sismember(self, key, member):
        return int(str(member) in self.sets.get(key, set()))

    def ttl(self, key):
        return self.expiry.get(key, -1)

    def pipeline(self):
        return _Pipe(self)

    # eval
    def eval(self, script, numkeys, *args):
        keys = list(args[:numkeys])
        argv = list(args[numkeys:])
        with self.guard:
            # P4：探测抢跑只避让 inflight，不读写 due。
            if "probe-claim" in script:
                return self._claim_probe(keys, argv)
            # B1-2 新增：`request_urge` 的 Lua（SET NX + 条件 DEL seen）。
            if "created and 1 or 0" in script:
                return self._request_urge(keys, argv)
            if "return -3" in script:
                return self._claim(keys, argv)
            if "return {0, '', 0}" in script:
                return self._finish(keys, argv)
            if "'HDEL', KEYS[2]" in script:
                return self._abort(keys, argv)
        raise AssertionError(f"未知脚本：{script[:40]!r}")

    def _claim(self, keys, argv):
        due_key, urge_key, inflight_key, exp_key, seen_key = keys
        sid, now, token, lease = str(argv[0]), float(argv[1]), str(argv[2]), float(argv[3])
        if sid in self.hashes.get(inflight_key, {}):
            return 0
        score = self.zsets.get(due_key, {}).get(sid)
        urge = self.strings.get(urge_key)
        effective = score
        # 与生产 `_CLAIM_LUA` 同形：催采只对「本台未消费过」生效。
        if urge is not None and sid not in self.sets.get(seen_key, set()):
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
        due_key, urge_key, inflight_key, exp_key, seen_key = keys
        sid, token, next_at, now = (
            str(argv[0]), str(argv[1]), float(argv[2]), float(argv[3]))
        current = self.hashes.get(inflight_key, {}).get(sid)
        if not current or not current.startswith(token + "|"):
            return [0, "", 0]
        del self.hashes[inflight_key][sid]
        self.zsets.get(exp_key, {}).pop(sid, None)
        urged = 0
        # 与生产 `_FINISH_LUA` 同形：GET urge + SISMEMBER seen 都为真才消费。
        if urge_key in self.strings and sid not in self.sets.get(seen_key, set()):
            self.sets.setdefault(seen_key, set()).add(sid)
            urge_ttl = self.expiry.get(urge_key, -1)
            if urge_ttl > 0:
                self.expiry[seen_key] = urge_ttl
            urged = 1
            next_at = now
        self.zsets.setdefault(due_key, {})[sid] = next_at
        # ★ B3-5：**不再写 HEARTBEAT_KEY**。worker 不许替派发器续心跳。
        return [1, str(next_at), urged]

    def _request_urge(self, keys, argv):
        urge_key, seen_key = keys
        moment, ttl = str(argv[0]), int(argv[1])
        if urge_key in self.strings:
            return 0
        self.strings[urge_key] = moment
        self.expiry[urge_key] = ttl
        # 只有真正创建了新一轮才清已消费集合。
        self.sets.pop(seen_key, None)
        self.expiry.pop(seen_key, None)
        return 1

    def _claim_probe(self, keys, argv):
        inflight_key, exp_key = keys
        sid, now, token, lease = (
            str(argv[0]), float(argv[1]), str(argv[2]), float(argv[3]))
        if sid in self.hashes.get(inflight_key, {}):
            return 0
        self.hashes.setdefault(inflight_key, {})[sid] = \
            f"{token}|{now}|{now + lease}"
        self.zsets.setdefault(exp_key, {})[sid] = now + lease
        return 1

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


class ProbeClaimTests(unittest.TestCase):
    """P4：探测抢跑**不读也不写 due**。"""

    def test_probe_can_claim_a_device_that_is_not_due(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        redis.zadd(DUE_KEY, {"7": 9_999.0})       # 远未到期
        before = dict(redis.zsets[DUE_KEY])
        claim = sched.claim_probe(7, lease_sec=300)
        self.assertIsNotNone(claim)
        self.assertEqual(redis.zsets[DUE_KEY], before)
        self.assertIn("7", redis.hashes[INFLIGHT_KEY])

    def test_probe_does_not_double_claim_an_inflight_device(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        self.assertIsNotNone(sched.claim_probe(7, lease_sec=300))
        self.assertIsNone(sched.claim_probe(7, lease_sec=300))

    def test_probe_abort_leaves_due_untouched(self):
        redis = FakeRedis()
        sched = scheduler(redis)
        redis.zadd(DUE_KEY, {"7": 9_999.0})
        claim = sched.claim_probe(7, lease_sec=300)
        sched.abort(claim)
        self.assertNotIn("7", redis.hashes.get(INFLIGHT_KEY, {}))
        self.assertEqual(redis.zsets[DUE_KEY]["7"], 9_999.0)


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

    def test_explicit_interval_sec_counts_queueing_time(self):
        """排队时间 Q 必须计入下一次排程（§30.28 B1）。

        场景：`started_wall`（派发时刻）早于 worker 真正开始（`started_mono`），
        中间的排队时间 Q 不计入 `finish()` 缺省的 elapsed（mono 差值）。若调用方
        （`celery_app`）不传 `interval_sec`，`Q + 执行时长 > P` 时 `next_at < now`、
        due 被排到过去。传 `interval_sec = time.time() - started_wall`（含 Q）后，
        `next_at` 必须 >= 当前墙钟，绝不再排到过去。
        """
        redis = FakeRedis()
        clock = _Clock(wall=1000.0, mono=0.0)
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 900})
        # 派发时刻 started_wall=1000；但 worker 过了 60 秒排队才开始干活（mono 仍近 0）
        claim = sched.claim(1, lease_sec=300)
        # 派发到现在（墙钟）已经过了 70 秒：其中 60 秒排队 + 10 秒执行。
        clock.wait(70)
        # 模拟 celery_app 传的 interval_sec = time.time() - started_wall（含排队 70 秒）
        queueing_interval = clock.wall - claim.started_wall  # 70.0
        info = sched.finish(claim, period_sec=90, interval_sec=max(90, queueing_interval))
        # 下一轮 due = started_wall + max(P, wall 差值) = 1000 + 90 = 1090 >= now(1070)
        self.assertAlmostEqual(info["interval_sec"], 90, places=3)
        self.assertGreaterEqual(redis.zsets[DUE_KEY]["1"], clock.wall,
                                msg="排队时间不计入时 due 会被排到过去")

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


class UrgeConsumptionTests(unittest.TestCase):
    """2026-11-05 B1-2 / B3-5：催采按台消费 + worker 不续派发器心跳。

    ★ `test_urge_reaches_every_switch` 专门钉住「不能用全局 GETDEL」：
    `URGE_KEY` 是全局单键，第一台 finish 就删掉它，其余 76 台就收不到催采。
    """

    def _run_once(self, redis, sched, sid, clock):
        claim = sched.claim(sid, lease_sec=300)
        self.assertIsNotNone(claim, f"sid={sid} 本应被催采立即到期")
        clock.wait(5)
        return sched.finish(claim, period_sec=150)

    def test_urge_applies_once_per_switch(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 5000})
        request_urge(redis, ttl_sec=300, now=clock.wall - 10)
        first = self._run_once(redis, sched, 1, clock)
        self.assertTrue(first["urged"])
        self.assertAlmostEqual(redis.zsets[DUE_KEY]["1"], clock.wall, places=3)
        # 第二次：due 已到期仍能 claim，但**不该再被催**（否则一次点击变反复重采）。
        second = self._run_once(redis, sched, 1, clock)
        self.assertFalse(second["urged"])
        self.assertGreater(redis.zsets[DUE_KEY]["1"], clock.wall,
                           msg="没有催采加成时应排回正常锚点")

    def test_claim_skips_consumed_switch_when_not_due(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 5000})
        request_urge(redis, ttl_sec=300, now=clock.wall - 10)
        self._run_once(redis, sched, 1, clock)
        # 把 due 放回未来，模拟「正常锚点」；seen 里已有本台 → 催采不该再拉它。
        redis.zadd(DUE_KEY, {"1": clock.wall + 150})
        self.assertIsNone(sched.claim(1, lease_sec=300))

    def test_urge_reaches_every_switch(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        ids = list(range(1, 78))
        for sid in ids:
            redis.zadd(DUE_KEY, {str(sid): 5000})
        request_urge(redis, ttl_sec=300, now=clock.wall - 10)
        for sid in ids:
            claim = sched.claim(sid, lease_sec=300)
            self.assertIsNotNone(claim, f"sid={sid} 没被催采")
            info = sched.finish(claim, period_sec=150)
            self.assertTrue(info["urged"], f"sid={sid} 没收到催采")
        self.assertEqual(len(redis.sets[URGE_SEEN_KEY]), 77)

    def test_second_click_does_not_reset_seen_or_extend_ttl(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 5000})
        first = request_urge(redis, ttl_sec=300, now=clock.wall - 10)
        self.assertFalse(first["coalesced"])
        self._run_once(redis, sched, 1, clock)
        self.assertIn("1", redis.sets[URGE_SEEN_KEY])
        again = request_urge(redis, ttl_sec=300, now=clock.wall)
        self.assertTrue(again["coalesced"])
        self.assertIn("1", redis.sets[URGE_SEEN_KEY], "重复点击不许清空已消费集合")
        self.assertEqual(redis.expiry[URGE_KEY], 300)

    def test_new_urge_after_expiry_resets_seen(self):
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        redis.zadd(DUE_KEY, {"1": 5000})
        request_urge(redis, ttl_sec=300, now=clock.wall - 10)
        self._run_once(redis, sched, 1, clock)
        redis.delete(URGE_KEY)              # 模拟 TTL 到期
        data = request_urge(redis, ttl_sec=300, now=clock.wall)
        self.assertFalse(data["coalesced"])
        self.assertNotIn(URGE_SEEN_KEY, redis.sets)
        redis.zadd(DUE_KEY, {"1": 5000})
        claim = sched.claim(1, lease_sec=300)
        self.assertIsNotNone(claim)
        self.assertTrue(sched.finish(claim, period_sec=150)["urged"])

    def test_finish_does_not_refresh_dispatcher_heartbeat(self):
        """B3-5：worker 的 finish 不许写心跳，否则派发器死了看板还会显示存活。"""
        redis = FakeRedis()
        clock = _Clock()
        sched = scheduler(redis, clock)
        sched.heartbeat()
        stamped = redis.strings[HEARTBEAT_KEY]
        self.assertEqual(redis.expiry[HEARTBEAT_KEY], 300)
        redis.zadd(DUE_KEY, {"1": 900})
        claim = sched.claim(1, lease_sec=300)
        clock.wait(40)
        sched.finish(claim, period_sec=150)
        self.assertEqual(redis.strings[HEARTBEAT_KEY], stamped)
        self.assertNotIn(URGE_SEEN_KEY, redis.expiry, "没有催采时不该动 seen 集合")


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
