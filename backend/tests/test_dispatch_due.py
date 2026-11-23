"""派发器：在途设备不许把额度吃光（2026-11-03 上线实测到的公平性缺陷）。

`claim` 刻意不改 due（崩溃后"下一次该什么时候跑"要留着），于是**在跑的台仍然
排在 due 集合最前面**。只按 `room` 取，每次取到的都是同一批在跑的台，其余到期
设备永远轮不到——实测 19 并发只跑出 11~12 台、中位间隔 150 → 271 秒。
"""

import types
import unittest

from netpulse.collect_schedule import DUE_KEY, Scheduler
from netpulse.collect_shell import dispatch_due
from tests.test_collect_schedule import FakeRedis, _Clock, scheduler


class DispatchFairnessTests(unittest.TestCase):
    def setUp(self):
        import unittest.mock as mock

        self.redis = FakeRedis()
        self.clock = _Clock()
        self.sched = scheduler(self.redis, self.clock)
        self.session = types.SimpleNamespace(get=self._get, scalars=self._scalars)
        self.patch = mock.patch(
            "netpulse.collect_health.device_lease_sec",
            lambda switch_id, **kwargs: 300)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def _get(self, model, switch_id):
        return types.SimpleNamespace(id=switch_id, is_active=True,
                                     vendor="huawei", collect_paused=False)

    def _scalars(self, stmt):
        # §30.28 D4：dispatch_due 改一次 `in_` 批查后，假 session 需支持 `scalars`。
        # 只处理 `Switch.id.in_(...)` 这一种形态（本测试唯一用到的地方）。
        where = stmt._where_criteria[0]
        ids = where.right.value
        return [self._get(None, sid) for sid in ids]

    def test_inflight_device_does_not_consume_the_budget(self):
        self.redis.zadd(DUE_KEY, {"1": 900, "2": 900})
        self.assertIsNotNone(self.sched.claim(1, lease_sec=300))  # 1 在跑
        claimed = []
        result = dispatch_due(session=self.session, schedule=self.sched,
                              limit=2, period_sec=150,
                              enqueue=lambda claim: claimed.append(claim.switch_id))
        self.assertEqual(claimed, [2],
                         "只取 room 条会把在跑的 1 又取一次，2 永远轮不到")
        self.assertEqual(result["claimed"], [2])

    def test_inflight_cap_is_still_enforced(self):
        self.redis.zadd(DUE_KEY, {str(i): 900 for i in range(1, 6)})
        self.sched.claim(1, lease_sec=300)
        self.sched.claim(2, lease_sec=300)
        claimed = []
        dispatch_due(session=self.session, schedule=self.sched, limit=3,
                     period_sec=150,
                     enqueue=lambda claim: claimed.append(claim.switch_id))
        self.assertEqual(len(claimed), 1, "3 个额度里已有 2 个在跑，只能再派 1 台")


class TrapProbeDispatchTests(unittest.TestCase):
    """P4：探测先占槽，周期轮用剩下的。"""

    def setUp(self):
        import unittest.mock as mock

        from netpulse import trap_probe

        self.trap_probe = trap_probe
        self.redis = FakeRedis()
        self.clock = _Clock()
        self.sched = scheduler(self.redis, self.clock)
        self.session = types.SimpleNamespace(get=self._get, scalars=self._scalars)
        self.patch = mock.patch(
            "netpulse.collect_health.device_lease_sec",
            lambda switch_id, **kwargs: 300)
        self.patch.start()
        self.env = mock.patch.dict("os.environ", {"TRAP_TRIGGERED_PROBE": "1"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.patch.stop()

    def _get(self, model, switch_id):
        return types.SimpleNamespace(id=switch_id, is_active=True,
                                     vendor="huawei", collect_paused=False)

    def _scalars(self, stmt):
        ids = stmt._where_criteria[0].right.value
        return [self._get(None, sid) for sid in ids]

    def test_probe_takes_a_slot_before_the_periodic_round(self):
        now = self.clock.now()
        self.redis.zadd(DUE_KEY, {"1": now - 1})
        self.trap_probe.request(self.redis, 1, now=now)
        probes, polls = [], []
        result = dispatch_due(
            session=self.session, schedule=self.sched, limit=1, period_sec=150,
            enqueue=lambda claim: polls.append(claim.switch_id),
            enqueue_probe=lambda claim: probes.append(claim.switch_id))
        self.assertEqual(probes, [1])
        self.assertEqual(polls, [], "额度只有 1 个，探测先占")
        self.assertEqual(result["probe_claimed"], [1])
        due = self.redis.zsets[DUE_KEY]["1"]
        self.assertEqual(due, now - 1, "探测不许改 due")

    def test_inflight_device_keeps_its_probe_request(self):
        now = self.clock.now()
        self.redis.zadd(DUE_KEY, {"1": now - 1})
        self.assertIsNotNone(self.sched.claim(1, lease_sec=300))  # 周期轮正在跑
        self.trap_probe.request(self.redis, 1, now=now)
        probes = []
        result = dispatch_due(
            session=self.session, schedule=self.sched, limit=2, period_sec=150,
            enqueue=lambda claim: None,
            enqueue_probe=lambda claim: probes.append(claim.switch_id))
        self.assertEqual(probes, [])
        self.assertEqual(result["probe_pending"], 1)
        self.assertIn("1", self.redis.zsets[self.trap_probe.PROBE_KEY])

    def test_paused_switch_probe_is_discarded(self):
        now = self.clock.now()
        self.trap_probe.request(self.redis, 3, now=now)
        self.session = types.SimpleNamespace(
            get=self._get, scalars=lambda stmt: [types.SimpleNamespace(
                id=3, is_active=True, vendor="huawei", collect_paused=True)])
        probes = []
        result = dispatch_due(
            session=self.session, schedule=self.sched, limit=2, period_sec=150,
            enqueue=lambda claim: None,
            enqueue_probe=lambda claim: probes.append(claim.switch_id))
        self.assertEqual(probes, [])
        self.assertEqual(result["probe_removed"], [3])
        self.assertNotIn("3", self.redis.zsets.get(self.trap_probe.PROBE_KEY, {}))


class TrapProbeDisabledTests(unittest.TestCase):
    def test_default_off_no_dispatch(self):
        import types as _types
        from netpulse import trap_probe

        redis = FakeRedis()
        sched = scheduler(redis, _Clock())
        redis.zadd(trap_probe.PROBE_KEY, {"1": 1_000_030.0})
        probes = []
        result = dispatch_due(
            session=_types.SimpleNamespace(get=lambda *a: None,
                                           scalars=lambda stmt: []),
            schedule=sched, limit=2, period_sec=150,
            enqueue=lambda claim: None,
            enqueue_probe=lambda claim: probes.append(claim.switch_id))
        self.assertEqual(probes, [])
        self.assertEqual(result["probe_pending"], 0)

