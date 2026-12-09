"""负载读数时间戳的写入语义（2026-12-09，V7 §26.6）。

守的是三条：
1. `load=None`（本轮没轮到 / 设备不可达）**不动** `cpu/mem` 与 `load_observed_at`
   ——否则“这轮没读”会把旧值伪装成新值；
2. 读了但没读到（`{"cpu": None, ...}`）如实写 NULL，**时间戳照样前进**；
3. 未配置凭证清值 + 清时间戳。

全部用例用 sqlite 内存库，不连达梦、不连设备。
"""

import unittest
from datetime import datetime, timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.models import Base, Switch, SwitchStatusModel
from netpulse.status_probe import GateResult
from netpulse.status_store import record_sample, record_unconfigured

NOW = datetime(2026, 12, 9, 1, 0, 0)


def _gate(state="online", snmp_ok=True):
    return GateResult(state, True if state == "online" else False, 3, snmp_ok, 100,
                      None, None)


class LoadTimestampTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            switch = Switch(name="sw-load", ip_address="192.0.2.10",
                            vendor="huawei", is_active=True)
            session.add(switch)
            session.commit()
            self.switch_id = switch.id

    def _row(self):
        with Session(self.engine) as session:
            return session.scalars(select(SwitchStatusModel).where(
                SwitchStatusModel.switch_id == self.switch_id)).one()

    def _sample(self, now, load):
        with Session(self.engine) as session:
            record_sample(session, self.switch_id, _gate(), now=now,
                          period_sec=150, load=load)
            session.commit()

    def test_load_not_attempted_keeps_values_and_timestamp(self):
        self._sample(NOW, {"cpu": 5, "mem": 20})
        later = NOW + timedelta(minutes=30)
        self._sample(later, None)
        row = self._row()
        self.assertEqual((row.cpu_percent, row.mem_percent), (5, 20))
        self.assertEqual(row.load_observed_at, NOW)
        self.assertEqual(row.observed_at, later)

    def test_load_attempted_null_clears_values_and_moves_timestamp(self):
        self._sample(NOW, {"cpu": 5, "mem": 20})
        later = NOW + timedelta(minutes=30)
        self._sample(later, {"enabled": True, "cpu": None, "mem": None})
        row = self._row()
        self.assertIsNone(row.cpu_percent)
        self.assertIsNone(row.mem_percent)
        self.assertEqual(row.load_observed_at, later)

    def test_load_values_move_timestamp(self):
        self._sample(NOW, {"cpu": 5, "mem": 20})
        later = NOW + timedelta(minutes=30)
        self._sample(later, {"cpu": 7, "mem": 30})
        row = self._row()
        self.assertEqual((row.cpu_percent, row.mem_percent), (7, 30))
        self.assertEqual(row.load_observed_at, later)

    def test_unconfigured_clears_timestamp(self):
        self._sample(NOW, {"cpu": 5, "mem": 20})
        with Session(self.engine) as session:
            record_unconfigured(session, self.switch_id, "snmp_credential_gap",
                                now=NOW + timedelta(minutes=5))
            session.commit()
        row = self._row()
        self.assertIsNone(row.cpu_percent)
        self.assertIsNone(row.mem_percent)
        self.assertIsNone(row.load_observed_at)


if __name__ == "__main__":
    unittest.main()