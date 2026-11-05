"""B1-3（H-16）：补种失败必须可见（2026-11-05）。

原来的形状：`collect_dispatch` 里 `seed_if_empty()` 抛异常只写一行
`log.exception`；`due_total==0` 时 `overdue=0`，`_schedule_state()` 判
`stalled=False`，派发器每 10 秒重试、没有 task_runs 行、界面无横幅——
**进程活着但零轮次**，且比 H-01（设备被 remove）更难发现。

判据必须能从「派发器写计数」一路走到「状态接口报停摆」，所以这里同时测：
① 连续 3 跳失败后计数键的值；② `Scheduler.state()` 暴露该值；
③ `_schedule_state()` 在 `due_total==0` 时报 `seed_failed`。
"""

import os
import sys
import unittest
from unittest import mock

from netpulse import status_service
from netpulse.celery_app import collect_dispatch
from netpulse.collect_schedule import SEED_FAIL_KEY, DUE_KEY, Scheduler

sys.path.insert(0, os.path.dirname(__file__))
from test_collect_schedule import FakeRedis, _Clock  # noqa: E402


class SeedFailureVisibilityTests(unittest.TestCase):
    def _dispatch_with_broken_db(self, redis, times=1):
        """让 `make_engine` 抛异常，模拟补种时 DM8 连不上。"""
        patches = [
            mock.patch("netpulse.collect_shell.snmp_enabled", return_value=True),
            mock.patch("netpulse.host_lock.redis_client", return_value=redis),
            mock.patch("netpulse.db.make_engine", side_effect=OSError("dm8 down")),
            mock.patch("netpulse.main.load_password", return_value="fixture"),
            mock.patch("netpulse.stores.configured_period", return_value=150),
            mock.patch("netpulse.stores.configured_workers", return_value=10),
        ]
        with _ExitStack(patches):
            for _ in range(times):
                collect_dispatch()

    def test_three_failed_dispatches_are_counted(self):
        redis = FakeRedis()
        self._dispatch_with_broken_db(redis, times=3)
        self.assertEqual(int(redis.strings[SEED_FAIL_KEY]), 3)
        self.assertEqual(redis.expiry[SEED_FAIL_KEY], 3600)

    def test_scheduler_state_exposes_count(self):
        redis = FakeRedis()
        redis.strings[SEED_FAIL_KEY] = "3"
        state = Scheduler(redis, clock=_Clock().now).state()
        self.assertEqual(state["seed_fail_count"], 3)

    def test_status_reports_seed_failed_when_due_is_empty(self):
        redis = FakeRedis()
        redis.strings[SEED_FAIL_KEY] = "3"
        with mock.patch("netpulse.host_lock.redis_client", return_value=redis):
            out = status_service._schedule_state()
        self.assertTrue(out["available"])
        self.assertEqual(out["due_total"], 0)
        self.assertEqual(out["seed_fail_count"], 3)
        self.assertTrue(out["stalled"])
        self.assertEqual(out["reason"], "seed_failed")

    def test_two_failures_or_nonempty_due_do_not_raise_stall(self):
        """不能把一次 DB 抖动报成停摆，也不能在已有 due 时误报。"""
        for count, due in ((2, 0), (3, 2)):
            with self.subTest(count=count, due=due):
                redis = FakeRedis()
                redis.strings[SEED_FAIL_KEY] = str(count)
                for sid in range(due):
                    redis.zadd(DUE_KEY, {str(sid): 9999})
                with mock.patch("netpulse.host_lock.redis_client", return_value=redis):
                    out = status_service._schedule_state()
                self.assertNotEqual(out["reason"], "seed_failed")

    def test_successful_seeding_resets_counter(self):
        """DB 恢复后计数必须清零，否则界面会一直挂着停摆。"""
        redis = FakeRedis()
        redis.strings[SEED_FAIL_KEY] = "3"
        patches = [
            mock.patch("netpulse.collect_shell.snmp_enabled", return_value=True),
            mock.patch("netpulse.host_lock.redis_client", return_value=redis),
            mock.patch("netpulse.collect_shell.seed_if_empty", return_value=0),
            mock.patch("netpulse.db.make_engine", return_value=_Engine()),
            mock.patch("netpulse.main.load_password", return_value="fixture"),
            mock.patch("netpulse.stores.configured_period", return_value=150),
            mock.patch("netpulse.stores.configured_workers", return_value=10),
            mock.patch("sqlalchemy.orm.Session", _SessionCtx),
        ]
        with _ExitStack(patches):
            collect_dispatch()
        self.assertNotIn(SEED_FAIL_KEY, redis.strings)


class _Engine:
    def dispose(self):
        pass

    def get_bind(self):
        return object()


class _SessionCtx:
    def __init__(self, engine):
        self.engine = engine

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def commit(self):
        pass


class _ExitStack:
    """避免引入 contextlib 之外的依赖；等价于 contextlib.ExitStack 的 enter 部分。"""
    def __init__(self, patches):
        self.patches = patches

    def __enter__(self):
        for patch in self.patches:
            patch.start()
        return self

    def __exit__(self, *args):
        for patch in reversed(self.patches):
            patch.stop()
        return False


if __name__ == "__main__":
    unittest.main()
