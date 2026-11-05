"""B3-3（H-03）端到端：`load_ports` → `PortState` → `load_block_effect`。

**为什么不能用假对象**：现有 `test_enforce_service.py` 传给 `load_block_effect`
的是带 `admin_status` 的手工对象，全绿；但生产里 `PortState` 原来**没这两个字段**，
`load_ports` 读出来的值在构造时被丢掉，`getattr(..., None)` 恒为 None →
按「仍在阻断」保守处理。结果：端口被人工 `undo shutdown` 恢复后，系统永久
不知情，`block_drift` 再也发现不了。

这里从**真实 sqlite 表**出发，走生产构造点 `load_inputs()`，再喂给
`load_block_effect()`。
"""

import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse import enforce_service
from netpulse.collect_store import load_inputs, load_ports
from netpulse.models import Base, BlockRecord, Switch, SwitchPort

NOW = datetime(2026, 11, 5, 7, 0, tzinfo=timezone.utc)
IFINDEX = 12


class PortStateWiringTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        sw = Switch(name="drift-fixture", ip_address="10.0.0.9", vendor="huawei",
                    is_active=True, collect_paused=False)
        self.session.add(sw)
        self.session.flush()
        self.sid = sw.id
        self.session.add(SwitchPort(
            switch_id=sw.id, port_ifindex=IFINDEX, port_name="GE0/0/12",
            role="user", admin_status="up", access_vlan=100,
        ))
        self.session.add(BlockRecord(
            switch_id=sw.id, port_ifindex=IFINDEX, port_name="GE0/0/12",
            action_taken="shutdown", result="success", released=False,
            mac_address="aa:bb:cc:00:00:01", created_at=NOW,
        ))
        self.session.commit()

    def _port_index(self):
        inputs = load_inputs(self.session, [self.sid], now=NOW)
        return {(port.switch_id, port.port_ifindex): port for port in inputs.ports}

    def test_load_ports_reads_admin_status(self):
        views = load_ports(self.session, [self.sid])
        self.assertEqual(len(views), 1)
        self.assertEqual(views[0].admin_status, "up")
        self.assertEqual(views[0].access_vlan, 100)

    def test_production_constructor_keeps_admin_status(self):
        """★ 接线断言：值必须活着走到 `PortState`，不是停在 `PortView`。"""
        port = self._port_index()[(self.sid, IFINDEX)]
        self.assertEqual(port.admin_status, "up")
        self.assertEqual(port.access_vlan, 100)

    def test_recovered_port_is_detected_as_no_longer_blocked(self):
        open_blocks = enforce_service.load_open_blocks(self.session)
        self.assertIn((self.sid, IFINDEX), open_blocks)
        effect = enforce_service.load_block_effect(open_blocks, self._port_index())
        self.assertFalse(effect[(self.sid, IFINDEX)],
                         "端口已是 up，不能还按『仍在阻断』处理")

    def test_shutdown_port_still_counts_as_blocked(self):
        port_row = self.session.query(SwitchPort).one()
        port_row.admin_status = "down"
        self.session.commit()
        effect = enforce_service.load_block_effect(
            enforce_service.load_open_blocks(self.session), self._port_index())
        self.assertTrue(effect[(self.sid, IFINDEX)])

    def test_missing_admin_status_stays_conservative(self):
        """V7 §5.2 第 5 条：缺值按「仍在阻断」，不许顺手改成放行。"""
        port_row = self.session.query(SwitchPort).one()
        port_row.admin_status = None
        self.session.commit()
        effect = enforce_service.load_block_effect(
            enforce_service.load_open_blocks(self.session), self._port_index())
        self.assertTrue(effect[(self.sid, IFINDEX)])


if __name__ == "__main__":
    unittest.main()
