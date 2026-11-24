"""`offline` 事件带「最后已知位置」（2026-11-24 告警页字段链路 P2）。

事故形状：这一行长期只写 `mac`，而「离线」恰恰是最需要定位来源的告警——
页面上有交换机列也填不出来，而同一循环里写 `device_location_history` 明明有位置。

钉住三条：
  ① disappear 的 offline 行带 `switch_id / port_ifindex / port_name`；
  ② 三件套与 `DeviceLocationHistory` **同值**（同一组表达式，不许各说一套）；
  ③ 台账位置已被 `unlocated` 清空时三列如实为 NULL，**不猜上一台**。

sqlite 内存库，不连达梦。
"""

import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.collect_store import persist_switch
from netpulse.models import Base, DetectionEvent, DeviceLocationHistory, Switch
from netpulse.settlement import LedgerRow, SettleOutcome

NOW = datetime(2026, 11, 24, 1, 0, tzinfo=timezone.utc)


class OfflineEventLocationTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        self.session.add(Switch(id=1, name="sw-1", ip_address="10.0.0.1",
                                vendor="huawei", is_active=True))
        self.session.commit()

    def _persist(self, rows, history):
        settled = SettleOutcome(rows=rows, history=history)
        return persist_switch(
            self.session, 1, settled, sightings=[], terminal="success",
            token="0000000000001-aaaaaaaaaaaa", now=NOW)

    def test_offline_event_carries_last_known_location(self):
        rows = {"aa": LedgerRow(mac="aa", current_switch_id=1,
                                current_port_ifindex=5,
                                current_port_name="GE0/0/5", status="offline")}
        self._persist(rows, [{"mac": "aa", "change_type": "disappear"}])

        event = self.session.scalars(
            select(DetectionEvent).where(DetectionEvent.event_type == "offline")
        ).one()
        self.assertEqual(event.switch_id, 1)
        self.assertEqual(event.port_ifindex, 5)
        self.assertEqual(event.port_name, "GE0/0/5")

    def test_event_and_location_history_agree(self):
        """两张表对同一次掉线不许各说一套——这是同表达式约束的落点。"""
        rows = {"aa": LedgerRow(mac="aa", current_switch_id=1,
                                current_port_ifindex=5,
                                current_port_name="GE0/0/5", status="offline")}
        self._persist(rows, [{"mac": "aa", "change_type": "disappear"}])

        event = self.session.scalars(
            select(DetectionEvent).where(DetectionEvent.event_type == "offline")
        ).one()
        history = self.session.scalars(
            select(DeviceLocationHistory).where(
                DeviceLocationHistory.change_type == "disappear")
        ).one()
        self.assertEqual(
            (event.switch_id, event.port_ifindex, event.port_name),
            (history.switch_id, history.port_ifindex, history.port_name))

    def test_cleared_location_stays_null(self):
        """`unlocated` 自愈把位置抹掉之后：如实写 NULL，不许回填上一台。"""
        rows = {"bb": LedgerRow(mac="bb", status="offline")}
        self._persist(rows, [{"mac": "bb", "change_type": "disappear"}])

        event = self.session.scalars(
            select(DetectionEvent).where(DetectionEvent.event_type == "offline")
        ).one()
        self.assertIsNone(event.switch_id)
        self.assertIsNone(event.port_ifindex)
        self.assertIsNone(event.port_name)


if __name__ == "__main__":
    unittest.main()
