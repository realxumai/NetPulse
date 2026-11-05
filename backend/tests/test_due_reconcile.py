"""B3-1（H-01）：停采恢复 / 新登记设备必须能回到 due（2026-11-05）。

原来唯一的补种入口是 `seed_if_empty()`，只在 **due 全空**时跑。一台设备被
`dispatch_due` 的 `not_eligible` 分支 `remove()` 之后，只要其它 76 台还在
due 里，它就永远回不来——覆盖率分母有它、排程集合没它，界面还看不出异常。
"""

import os
import sys
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.collect_schedule import DUE_KEY, Scheduler
from netpulse.collect_shell import reconcile_due, seed_if_empty
from netpulse.models import Base, Switch

sys.path.insert(0, os.path.dirname(__file__))
from test_collect_schedule import FakeRedis, _Clock  # noqa: E402


class DueReconcileTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        for idx in range(1, 4):
            self.session.add(Switch(
                name=f"sw-{idx}", ip_address=f"10.0.0.{idx}", vendor="huawei",
                is_active=True, collect_paused=False,
            ))
        self.session.commit()
        self.redis = FakeRedis()
        self.clock = _Clock()
        self.sched = Scheduler(self.redis, clock=self.clock.now,
                               monotonic=lambda: self.clock.mono)
        self.sched.seed([1, 2, 3], period_sec=150, jitter=False)
        self.anchor = dict(self.redis.zsets[DUE_KEY])

    def test_seed_if_empty_cannot_cover_partial_loss(self):
        """钉住「为什么必须新增对账」：due 非空时原入口什么也不做。"""
        self.sched.remove(2)
        self.assertEqual(seed_if_empty(self.session, self.sched, period_sec=150), 0)
        self.assertNotIn("2", self.sched.due_members())

    def test_reconcile_restores_removed_switch_and_claim_works(self):
        """端到端：remove → 对账补种 → 下一跳能 claim 到这台。"""
        self.sched.remove(2)
        self.assertEqual(reconcile_due(self.session, self.sched, period_sec=150), 1)
        self.assertEqual(self.sched.due_members(), {"1", "2", "3"})
        # ZADD NX 不许毁掉其它台的锚点。
        self.assertEqual(self.redis.zsets[DUE_KEY]["1"], self.anchor["1"])
        self.assertEqual(self.redis.zsets[DUE_KEY]["3"], self.anchor["3"])
        # jitter=False → 立即到期，下一跳就能派发。
        self.assertIsNotNone(self.sched.claim(2, lease_sec=300))

    def test_reconcile_is_idempotent(self):
        self.assertEqual(reconcile_due(self.session, self.sched, period_sec=150), 0)
        self.assertEqual(reconcile_due(self.session, self.sched, period_sec=150), 0)
        self.assertEqual(self.redis.zsets[DUE_KEY], self.anchor)

    def test_paused_switch_is_not_reseeded(self):
        """停采中的设备不该被对账拉回来（分母口径与 `collect_targets` 一致）。"""
        from netpulse.models import Switch as SwitchModel

        row = self.session.get(SwitchModel, 3)
        row.collect_paused = True
        self.session.commit()
        self.sched.remove(3)
        self.assertEqual(reconcile_due(self.session, self.sched, period_sec=150), 0)
        self.assertNotIn("3", self.sched.due_members())


if __name__ == "__main__":
    unittest.main()
