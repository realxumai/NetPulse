"""W2-4：周期采集（beat）接线。V7 §2.5.2 / §4.3.8。

四组判据：

① **beat 真的会注册任务**——原来 `beat_schedule()` 函数存在但**从来没有被调用过**
   （`app.conf.beat_schedule = {}`），所以即使开了 `SNMP_COLLECT_ENABLED` 也从不自动跑。
   **「函数存在」不等于「函数被用上」**，这类缺陷只有真开 beat 才暴露。
② **周期用配置里的 `P`**，不写死 60；`P=60` 在现架构下达不到（墙钟下限约 65~67 秒）。
③ **手工轮与 beat 轮互斥**（跨进程）——两轮同时跑会让**同一轮数据被算两次**，
   `miss_rounds` 推进两次 → 在线终端被误判离线（§4.5）。
④ **`P` 的人工确认纪律**与副本数同款：不确认不写、越界不写、写前写审计。
"""

import os
import unittest

from netpulse.collect_shell import tick
from netpulse.host_lock import RoundLock
from netpulse.stores import (
    DEFAULT_COLLECT_PERIOD_SEC,
    MAX_COLLECT_PERIOD_SEC,
    MIN_COLLECT_PERIOD_SEC,
    FileReplicaStore,
    configured_period,
)


class FakeRedis:
    def __init__(self, broken=False):
        self.broken = broken
        self.store = {}
        self.expiry = {}

    def set(self, key, value, nx=False, ex=None):
        if self.broken:
            raise ConnectionError("down")
        if nx and key in self.store:
            return False
        self.store[key] = value
        if ex:
            self.expiry[key] = int(ex)
        return True

    def get(self, key):
        if self.broken:
            raise ConnectionError("down")
        return self.store.get(key)

    def eval(self, script, numkeys, key, *args):
        if self.broken:
            raise ConnectionError("down")
        if self.store.get(key) != args[0]:
            return 0
        if "del" in script:
            self.store.pop(key, None)
            return 1
        return 0


class PeriodStoreTests(unittest.TestCase):
    def test_period_round_trips_through_the_same_file(self):
        """副本数与周期**同一个文件**（都是运行参数，都不进表）。"""
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            store = FileReplicaStore(Path(tmp) / "collect_replicas.json")
            self.assertIsNone(store.get_period())
            self.assertEqual(configured_period(store), DEFAULT_COLLECT_PERIOD_SEC)
            store.set(19)
            store.set_period(90)
            self.assertEqual(store.get(), 19)
            self.assertEqual(store.get_period(), 90)
            # **先读文件的老内容不能被覆盖掉**
            self.assertEqual(store.get(), 19)
            self.assertEqual(store.get_period(), 90)

    def test_period_out_of_range_falls_back_to_the_default(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            store = FileReplicaStore(Path(tmp) / "collect_replicas.json")
            store.set_period(5)
            self.assertEqual(configured_period(store), DEFAULT_COLLECT_PERIOD_SEC)
            store.set_period(99999)
            self.assertEqual(configured_period(store), DEFAULT_COLLECT_PERIOD_SEC)
            store.set_period(0)
            self.assertEqual(configured_period(store), DEFAULT_COLLECT_PERIOD_SEC)

    def test_default_period_is_ninety(self):
        """`P=90` 是 W5-2 的实测口径（墙钟中位 62.4 秒，余量 21~28 秒）。

        **`P=60` 达不到**：每轮 14.6~18.8 秒的固定开销不随副本数变化，
        墙钟下限约 65~67 秒。
        """
        self.assertEqual(DEFAULT_COLLECT_PERIOD_SEC, 90)
        self.assertEqual(MIN_COLLECT_PERIOD_SEC, 30)
        self.assertEqual(MAX_COLLECT_PERIOD_SEC, 3600)

    def test_source_distinguishes_confirmed_from_fallback(self):
        """回落值必须能被认出来（2026-10-30，A6）。

        `None`（没配）与「配了个正好等于默认值的数」在数字上一样，
        可运维语义完全不同：前者没人确认过，后者是人工拍的。
        分不开就会出现「W 是多少」只能去翻文件才说得清。
        """
        import tempfile
        from pathlib import Path

        from netpulse.stores import (
            DEFAULT_COLLECT_WORKERS,
            SOURCE_DEFAULT,
            SOURCE_STORED,
            period_state,
            workers_state,
        )

        with tempfile.TemporaryDirectory() as tmp:
            store = FileReplicaStore(Path(tmp) / "collect_replicas.json")
            empty = workers_state(store)
            self.assertEqual(empty["value"], DEFAULT_COLLECT_WORKERS)
            self.assertEqual(empty["source"], SOURCE_DEFAULT)
            self.assertEqual(empty["default"], DEFAULT_COLLECT_WORKERS)
            self.assertEqual(period_state(store)["source"], SOURCE_DEFAULT)

            store.set(19)
            store.set_period(150)
            self.assertEqual(workers_state(store)["source"], SOURCE_STORED)
            self.assertEqual(period_state(store)["period_sec"], 150)
            self.assertEqual(period_state(store)["source"], SOURCE_STORED)

    def test_dirty_period_reports_fallback_not_stored(self):
        """越界值当脏值：**回落后来源仍要说实话**，不能因为
        `configured_period()` 吐出 90 就标成 stored。"""
        import tempfile
        from pathlib import Path

        from netpulse.stores import SOURCE_DEFAULT, period_state

        with tempfile.TemporaryDirectory() as tmp:
            store = FileReplicaStore(Path(tmp) / "collect_replicas.json")
            store.set_period(5)
            state = period_state(store)
            self.assertEqual(state["period_sec"], DEFAULT_COLLECT_PERIOD_SEC)
            self.assertEqual(state["source"], SOURCE_DEFAULT)


class BeatScheduleTests(unittest.TestCase):
    def _with_env(self, **env):
        """临时改环境变量。**用 `contextlib.contextmanager`**——
        写成生成器函数却当上下文管理器用会报「generator 不支持上下文管理器协议」。"""
        import contextlib

        @contextlib.contextmanager
        def _cm():
            old = dict(os.environ)
            try:
                for key, value in env.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
                yield
            finally:
                os.environ.clear()
                os.environ.update(old)

        return _cm()

    def test_beat_registers_only_maintenance_when_the_switch_is_off(self):
        """§26.2 / §26.6：滚动与清理是纯 SQL 任务，**不依赖采集开关**；
        开关关着时登记的只有它们。"""
        with self._with_env(SNMP_COLLECT_ENABLED=None):
            import importlib

            from netpulse import celery_app

            importlib.reload(celery_app)
            schedule = celery_app.beat_schedule()
            self.assertEqual(list(schedule), ["status-maintenance"])
            self.assertEqual(schedule["status-maintenance"]["task"],
                             "netpulse.status_maintenance")

    def test_beat_registers_the_task_with_the_configured_period(self):
        """**`app.conf.beat_schedule` 必须真的被赋值**——原来的缺陷就在这。"""
        with self._with_env(SNMP_COLLECT_ENABLED="1"):
            import importlib

            from netpulse import celery_app

            importlib.reload(celery_app)
            schedule = celery_app.beat_schedule()
            self.assertIn("collect-huawei", schedule)
            entry = schedule["collect-huawei"]
            self.assertEqual(entry["task"], "netpulse.collect_tick")
            self.assertEqual(entry["options"]["queue"], "collect")
            # 周期取配置的 `P`（默认 90），**不写死 60**。
            # **比的是 `configured_period()` 而不是常量**：现场会把 `P` 确认成别的值
            # （2026-10-30 定为 150），写死默认值等于「一旦运维确认了 P，这条单测就红」。
            # 常量本身由 `PeriodTests` 单独钉住。
            self.assertEqual(entry["schedule"], float(configured_period()))
            # **★ 函数存在不等于被用上**——这一条盯的就是原来那个缺陷。
            self.assertEqual(celery_app.app.conf.beat_schedule, schedule)


class RoundLockTests(unittest.TestCase):
    def test_only_one_holder_at_a_time(self):
        redis = FakeRedis()
        first = RoundLock(redis)
        second = RoundLock(redis)
        self.assertTrue(first.try_acquire())
        self.assertFalse(second.try_acquire(),
                         "两轮采集不能同时跑（同一轮数据会被算两次）")
        first.release()
        self.assertTrue(second.try_acquire())

    def test_release_does_not_delete_another_holder_lock(self):
        redis = FakeRedis()
        lock = RoundLock(redis)
        lock.try_acquire()
        redis.store["netpulse:collect:round"] = "other-process"
        lock.release()
        # 假 Redis 返回字符串（真 Redis 返回 bytes）——**比较前先归一**
        current = redis.get("netpulse:collect:round")
        if isinstance(current, bytes):
            current = current.decode("ascii")
        self.assertEqual(current, "other-process")

    def test_falls_back_to_a_process_lock_when_redis_is_down(self):
        """Redis 不可用 → 回落进程内锁（**只在单副本部署下安全**）。"""
        lock = RoundLock(FakeRedis(broken=True))
        self.assertTrue(lock.try_acquire())
        self.assertFalse(lock.try_acquire())


class CollectTickWiringTests(unittest.TestCase):
    def test_collect_tick_passes_a_redis_backed_round_lock(self):
        """**beat 轮必须拿跨进程的那把锁**（V7 §2.5.2）。

        `collect_tick` 原来调 `tick(...)` 时没传 `round_lock`，于是落到
        `process_round_lock()`——它的 `client` 是 `None`，**只在同一个进程里互斥**。
        worker 是 `concurrency=2`，两个 tick 落在两个子进程里就各自拿到一把，
        两轮真的重叠。2026-10-30 停摆演练补跑时实测到一次（06:22:41 与 06:23:48
        两轮并行，37/15 台记 `drop: per-host lock busy`）。

        **这条只能测接线**：`TickMutexTests` 全都自己 `RoundLock(fake_redis)` 传进去，
        测的是「锁给对了会挡住」，测不到「`collect_tick` 到底传没传」——
        与 `load_inputs` 漏搬 trunk 列是同一类静默失效。
        """
        from unittest import mock

        from netpulse import celery_app

        captured = {}

        def fake_tick(**kwargs):
            captured.update(kwargs)
            return {"dispatched": False, "reason": "test"}

        class FakeSession:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def commit(self):
                pass

        class FakeEngine:
            def dispose(self):
                pass

        fake_redis = FakeRedis()
        with mock.patch.object(celery_app, "tick", fake_tick), \
                mock.patch("netpulse.collect_shell.snmp_enabled", lambda: True), \
                mock.patch("netpulse.db.make_engine", lambda *a, **k: FakeEngine()), \
                mock.patch("netpulse.crypto.load_keys", lambda text: ()), \
                mock.patch("netpulse.main.load_master", lambda: b"key"), \
                mock.patch("netpulse.main.load_password", lambda: "pw"), \
                mock.patch("netpulse.host_lock.redis_client", lambda: fake_redis), \
                mock.patch("sqlalchemy.orm.Session", lambda engine: FakeSession()):
            celery_app.collect_tick()

        self.assertIn("round_lock", captured, "beat 轮没传轮次锁会静默退回进程内锁")
        lock = captured["round_lock"]
        self.assertIsNotNone(lock.client, "轮次锁必须是 Redis 支撑的跨进程锁")
        self.assertTrue(lock.try_acquire())
        self.assertFalse(lock.try_acquire())


class TickMutexTests(unittest.TestCase):
    def test_tick_reports_round_busy_when_the_lock_is_held(self):
        """锁被占着 → `round_busy`，**不取数**。"""
        redis = FakeRedis()
        holder = RoundLock(redis)
        self.assertTrue(holder.try_acquire())
        result = tick(enabled=True, session=object(), round_lock=holder)
        self.assertFalse(result["dispatched"])
        self.assertEqual(result["reason"], "round_busy")

    def test_tick_needs_a_session_before_touching_the_lock(self):
        """没有会话时**不碰锁**——不该为一个跑不了的轮次占住全局锁。"""
        redis = FakeRedis()
        lock = RoundLock(redis)
        result = tick(enabled=True, session=None, round_lock=lock)
        self.assertEqual(result["reason"], "needs_session")
        # 锁还没被拿（随后能拿到）
        self.assertTrue(lock.try_acquire())

    def test_disabled_switch_never_touches_the_lock(self):
        redis = FakeRedis()
        lock = RoundLock(redis)
        result = tick(enabled=False, session=object(), round_lock=lock)
        self.assertEqual(result["reason"], "snmp_collect_disabled")
        self.assertTrue(lock.try_acquire())


if __name__ == "__main__":
    unittest.main()
