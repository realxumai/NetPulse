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
import time
import unittest
from unittest import mock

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
    def __init__(self, broken=False, set_broken=False):
        self.broken = broken
        # **只让 `set` 坏**：这就是 2026-11-02 复核查出的那半个降级口——
        # `RoundLock.try_acquire` 在 `set()` 抛异常时照样返回 True，而 `client` 非空。
        # 那时如果照常起续租线程，比对 owner 必然失败，`renew_failed()` 会恒真。
        self.set_broken = set_broken
        self.store = {}
        self.expiry = {}

    def set(self, key, value, nx=False, ex=None):
        if self.broken or self.set_broken:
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
            self.expiry.pop(key, None)
            return 1
        if "expire" in script:
            # `_RENEW_LUA` 的真实语义：比对上 owner 才把 TTL 重置回租约。
            self.expiry[key] = int(args[1])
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

    def test_beat_registers_the_task_with_a_fixed_watchdog_interval(self):
        """**`app.conf.beat_schedule` 必须真的被赋值**——原来的缺陷就在这。

        2026-11-03 起 beat 只当**看门狗**：间隔是常量 `COLLECT_WATCHDOG_SEC`，
        **不是 `P`**。真实节奏由 `due` 键决定（`collect_schedule.py`），
        所以改 `P` 不再需要重启 beat——这条同时钉住「P 变了 schedule 也不变」。
        """
        from netpulse.collect_schedule import COLLECT_WATCHDOG_SEC

        with self._with_env(SNMP_COLLECT_ENABLED="1"):
            import importlib

            from netpulse import celery_app

            importlib.reload(celery_app)
            schedule = celery_app.beat_schedule()
            self.assertIn("collect-huawei", schedule)
            entry = schedule["collect-huawei"]
            self.assertEqual(entry["task"], "netpulse.collect_tick")
            self.assertEqual(entry["options"]["queue"], "collect")
            self.assertEqual(entry["schedule"], float(COLLECT_WATCHDOG_SEC))
            self.assertGreater(COLLECT_WATCHDOG_SEC, 0)
            self.assertLess(COLLECT_WATCHDOG_SEC, MIN_COLLECT_PERIOD_SEC,
                            "看门狗必须比 P 的下限还密，否则投递抖动吃掉整个间隔")
            # **改 `P` 不影响 beat**（`configured_period` 在结算时现读）。
            from netpulse import stores

            with mock.patch.object(stores, "configured_period", lambda *a, **k: 777):
                self.assertEqual(celery_app.beat_schedule()["collect-huawei"]["schedule"],
                                 float(COLLECT_WATCHDOG_SEC))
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


class RoundLeaseTests(unittest.TestCase):
    """轮次锁的**租约与续租**（2026-11-02，V7 §5.6 ① 与 §2.4 第 3·4 条）。

    旧形状是 `max(180, 2×P)` 一把定死、**且没有任何续租**：`P=150` 给 300 秒，
    而实测轮长上界 517.9 秒。租约一到 key 自己消失，正在跑的那一轮毫不知情，
    下一轮 `try_acquire` 照样成功 → 两轮真并行（同一批 40 个有效轮实测 **19 次重叠、
    最大 190.6 秒**，并行轮当场丢 39 台）。
    """

    KEY = "netpulse:collect:round"

    def test_renew_resets_the_lease_back_to_the_ttl_we_acquired(self):
        redis = FakeRedis()
        lock = RoundLock(redis)
        self.assertTrue(lock.try_acquire(300))
        self.assertEqual(redis.expiry[self.KEY], 300)
        redis.expiry[self.KEY] = 21          # 模拟 TTL 正在往下掉
        self.assertTrue(lock.renew())
        self.assertEqual(redis.expiry[self.KEY], 300,
                         "续租要把租约重置回拿锁时那一个，不是加一点")

    def test_renew_after_the_lock_changed_hands_reports_failure(self):
        redis = FakeRedis()
        lock = RoundLock(redis)
        lock.try_acquire(300)
        redis.store[self.KEY] = "another-round"   # 租约到期后被别人拿走
        self.assertFalse(lock.renew(), "比对不上就不许给别人续命")
        self.assertTrue(lock.renew_failed())
        lock.release()
        redis.store.pop(self.KEY, None)     # 占着 key 的那一轮结束了
        self.assertTrue(lock.try_acquire(300))
        self.assertFalse(lock.renew_failed(), "新的一轮从零开始，不背上一轮的失败")

    def test_a_transient_renew_failure_stays_sticky_for_the_round(self):
        """**粘性**：Redis 抖一下会让这一跳失败，即使下一跳又续上了，
        本轮也当「失败过」处理。§2.4 第 4 条要的是「失败过就要停」，
        不是「最后那一刻还拿着锁就没事」——中间那一跳里锁可能已经被别人拿走过。"""
        redis = FakeRedis()
        lock = RoundLock(redis)
        self.assertTrue(lock.try_acquire(300))
        redis.broken = True
        self.assertFalse(lock.renew(), "Redis 断了不抛异常，只记失败")
        self.assertTrue(lock.renew_failed())
        redis.broken = False
        self.assertTrue(lock.renew(), "锁其实还在手上，这一跳续得上")
        self.assertTrue(lock.renew_failed(), "但本轮的粘性位不许因为这一跳成功就清零")

    def test_error_and_lost_are_two_different_answers(self):
        """续租必须**分得清**「锁没了」与「Redis 断了」：
        前者停手，后者继续试——一次抖动就把续租线程停掉，等于亲手把 512 秒的租约
        变成「本轮剩下的时间没有互斥」，那正是这次要修的重叠本身。"""
        redis = FakeRedis()
        lock = RoundLock(redis)
        lock.try_acquire(300)
        redis.broken = True
        self.assertEqual(lock.renew_ex(), "error")
        redis.broken = False
        redis.store[self.KEY] = "another-round"
        self.assertEqual(lock.renew_ex(), "lost")
        self.assertEqual(lock.renew_ex(), "lost")

    def test_the_renewer_keeps_trying_after_a_transient_error(self):
        from unittest import mock

        redis = FakeRedis()
        lock = RoundLock(redis)
        with mock.patch("netpulse.host_lock.RENEW_INTERVAL_SEC", 0.02):
            self.assertTrue(lock.try_acquire(300))
            redis.broken = True                 # 抖一段
            time.sleep(0.12)
            redis.broken = False
            redis.expiry[self.KEY] = 7          # 让 TTL 掉下去
            deadline = 0.0
            while redis.expiry[self.KEY] == 7 and deadline < 1.0:
                time.sleep(0.02)
                deadline += 0.02
            self.assertEqual(redis.expiry[self.KEY], 300,
                             "抖动之后续租线程还得活着把租约拉回来")
            self.assertTrue(lock.renew_failed(), "但本轮仍然按「失败过」记账")

    def test_renew_never_reads_the_current_owner_from_redis(self):
        """**§2.4 第 3 条**：owner 必须是「自己拿到锁时那一个」。
        现读的话，锁易手之后会拿**别人的 owner** 去续，比对必然通过——
        于是给别人的轮次续命，自己那轮该停却不停。"""
        import inspect

        from netpulse.host_lock import RoundLock as _RoundLock

        body = inspect.getsource(_RoundLock.renew) + inspect.getsource(_RoundLock.renew_ex)
        self.assertIn("self._owner", body)
        self.assertNotIn("client.get(", body,
                         "现读 Redis 拿 owner 就是「拿别人的标识续自己的命」")

    def test_the_set_call_failing_does_not_start_a_renewer(self):
        """**★ 反向用例（复核查出的第二半个降级口）**：`set()` 抛异常时
        `try_acquire` 仍返回 True，但**那把 key 不是我们的**，且 `client` 非空。
        照原设计起续租线程 → 比对失败 → `renew_failed()` 恒真 →
        本轮 `enforce` 被静默取消；另一侧还可能给**别人正在跑的轮次**续期。"""
        redis = FakeRedis(set_broken=True)
        lock = RoundLock(redis)
        self.assertTrue(lock.try_acquire(300), "读可降级，这一轮还是要能跑")
        self.assertTrue(lock.degraded, "但跨进程互斥此刻不成立，必须说真话")
        self.assertFalse(lock.renewal_running(), "降级的那一把不是真锁，不该起续租线程")
        self.assertFalse(lock.renew_failed())

    def test_the_process_lock_is_degraded_and_never_renews(self):
        lock = RoundLock()                      # `process_round_lock()` 的形状
        self.assertTrue(lock.try_acquire(300))
        self.assertTrue(lock.degraded)
        self.assertFalse(lock.renewal_running())
        self.assertFalse(lock.renew_failed())

    def test_release_stops_the_renewer_and_does_not_delete_another_holders_key(self):
        from unittest import mock

        redis = FakeRedis()
        lock = RoundLock(redis)
        with mock.patch("netpulse.host_lock.RENEW_INTERVAL_SEC", 0.02):
            self.assertTrue(lock.try_acquire(300))
            self.assertTrue(lock.renewal_running())
            redis.expiry[self.KEY] = 5          # 让它掉下去
            deadline = 1.0
            stepped = 0.0
            while redis.expiry[self.KEY] == 5 and stepped < deadline:
                time.sleep(0.02)
                stepped += 0.02
            self.assertEqual(redis.expiry[self.KEY], 300, "续租线程要把租约拉回来")
            # 锁已经易手：释放走的是 owner 比对，删不掉别人的 key
            redis.store[self.KEY] = "another-round"
            lock.release()
            self.assertEqual(redis.store[self.KEY], "another-round")
            self.assertFalse(lock.renewal_running())


class RoundLockWiringTests(unittest.TestCase):
    """**两个入口的接线**——这条只能测接线。

    2026-10-30 修的正是「beat 侧漏传 `round_lock`」，而所有锁语义的单测都自己构锁传进去，
    测不到「到底传没传」；`load_inputs` 漏搬 trunk 列也是同一类**静默失效 + 单测全绿**。
    所以 C2（租约现算）与 C3（把锁交给本轮）**各自**在两个入口上钉一遍，
    一条只测单边的用例挡不住「漏一处」。
    """

    KEY = "netpulse:collect:round"

    class SpyLock:
        """记录 `try_acquire` 收到的租约值，并交出 owner 供断言。"""

        def __init__(self, redis):
            self.redis = redis
            self.ttl = None
            self.released = False

        def try_acquire(self, ttl_sec):
            self.ttl = ttl_sec
            return self.redis.set(RoundLockWiringTests.KEY, "spy-owner",
                                  nx=True, ex=ttl_sec)

        def renew_failed(self):
            return False

        @property
        def degraded(self):
            return False

        def release(self):
            self.released = True

    def test_beat_entry_uses_the_measured_lease_and_passes_the_lock(self):
        from unittest import mock

        from netpulse import collect_shell

        captured = {}

        def fake_run(session, **kwargs):
            captured.update(kwargs)
            return {"dispatched": True, "reason": "dispatched"}

        redis = FakeRedis()
        spy = self.SpyLock(redis)
        session = object()
        with mock.patch.object(collect_shell, "round_lease_sec",
                               lambda period, **kw: 777), \
                mock.patch("netpulse.collect_worker.run_collect_round", fake_run):
            collect_shell.tick(enabled=True, session=session, round_lock=spy)

        self.assertEqual(spy.ttl, 777,
                         "beat 入口没走 round_lease_sec 会退回写死的 2×P")
        self.assertIs(captured.get("round_lock"), spy,
                      "beat 轮没把锁交给本轮，续租失败就挡不住 enforce")
        self.assertTrue(spy.released, "拿到锁就必须释放")

    def test_urge_path_does_not_take_the_round_lock_here(self):
        """**催采不再并行跑轮**（2026-11-03，单入口）：API 侧只置标志，
        轮次锁只由 worker 的 `tick()` 拿。这条替换原来的「手工入口接线」用例——
        手工入口已删除，**测不到的东西不要留着假装还守着**。

        真正的 202/409/审计 判据在 `test_dm.py::TaskRunAndManualDmTests`。
        """
        from netpulse.collect_urge import urge
        from netpulse.errors import ApiError

        class Redis:
            def __init__(self):
                self.store = {}

            def set(self, key, value, nx=False, ex=None):
                if nx and key in self.store:
                    return False
                self.store[key] = value
                return True

        redis = Redis()
        user = type("U", (), {"username": "tester"})()
        with mock.patch.dict(os.environ, {"SNMP_COLLECT_ENABLED": "0"}):
            with self.assertRaises(ApiError) as caught:
                urge(object(), redis=redis, period_sec=150, engine=None,
                     user=user, now=None, ip_source=None)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.message, "collect_disabled")
        self.assertEqual(redis.store, {}, "开关关着时不该留下没人消费的标志")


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
        self.assertIn("schedule", captured,
                      "beat 轮没传排程器会绕开 due 闸门，看门狗每 10 秒开一轮")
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
