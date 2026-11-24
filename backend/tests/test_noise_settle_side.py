"""settle 侧不再写「无位置 + `uplink_only` / `multi_port_same_switch`」这两类行
（2026-11-24 告警噪声治理 P2）。

## 为什么

同一个未授权 MAC 的同一件事被写**两遍**：`persist_switch` 一行 `unauthorized`，
判定侧 `persist_decision_events` 一行 `event_type=reason`（`uplink_only`）。
两行的 `mac` / `switch_id`(NULL) / `port_ifindex`(NULL) / `detail` 逐字段相同，
差的只有 `event_type`。P1 把「每台各报一次」的倍数链收敛之后，剩下的是纯重复。

## 钉住什么

① 无位置 + 那两类原因 → **不落库**；
② 同批有位置的 `unauthorized` → **照落**（安全绳：不能顺手把可定位的也吞了）；
③ `mac_flap` → **照落**（状态变化，不是同一次事件的第二份副本）；
④ `settled.events` **输入未被裁剪**——判定链拿的仍是全量。

sqlite 内存库，不连达梦。
"""

import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.collect_store import UNPLACED_REASONS, persist_switch
from netpulse.models import Base, DetectionEvent, Switch
from netpulse.settlement import SettleOutcome

NOW = datetime(2026, 11, 24, 1, 0, tzinfo=timezone.utc)


class SettleSideNoiseTests(unittest.TestCase):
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

    def _persist(self, events):
        settled = SettleOutcome(rows={}, events=list(events), history=[])
        persist_switch(self.session, 1, settled, sightings=[], terminal="success",
                       token="0000000000001-aaaaaaaaaaaa", now=NOW)
        self.session.commit()
        return settled

    def _rows(self):
        return list(self.session.scalars(select(DetectionEvent)))

    def test_unplaced_unauthorized_is_not_written(self):
        self._persist([{"event_type": "unauthorized", "mac": "aa",
                        "port_role": "unknown", "reason": "uplink_only"}])
        self.assertEqual(self._rows(), [])

    def test_multi_port_same_switch_is_not_written(self):
        """两类原因都要管——只跳过 `uplink_only` 等于当下一半没做。"""
        self._persist([{"event_type": "unauthorized", "mac": "bb",
                        "reason": "multi_port_same_switch"}])
        self.assertEqual(self._rows(), [])

    def test_located_unauthorized_is_still_written(self):
        """**安全绳**：有位置的那批一行都不许少。"""
        self._persist([{"event_type": "unauthorized", "mac": "cc", "switch_id": 1,
                        "port_ifindex": 7, "port_name": "GE0/0/7",
                        "port_role": "user", "reason": "no_policy"}])
        rows = self._rows()
        self.assertEqual([(r.event_type, r.mac_address, r.switch_id) for r in rows],
                         [("unauthorized", "cc", 1)])

    def test_mac_flap_is_still_written(self):
        """`mac_flap` 是状态变化，不是第二份副本——一律照落。

        第二个用例是防御性的：`mac_flap` 现在不带 `reason`，但那是 `settlement`
        的实现细节；判据里带 `event_type == "unauthorized"` 就是为这一步。
        """
        self._persist([{"event_type": "mac_flap", "mac": "dd",
                        "enqueue_enforce": False},
                       {"event_type": "mac_flap", "mac": "ff",
                        "reason": "uplink_only"}])
        self.assertEqual([r.event_type for r in self._rows()],
                         ["mac_flap", "mac_flap"])

    def test_other_event_types_untouched(self):
        """原本就被跳过的类型（`skipped_*` 等由投递侧产出）不受影响。"""
        self._persist([{"event_type": "appear", "mac": "ee", "reason": "uplink_only"}])
        self.assertEqual(self._rows(), [])

    def test_input_events_are_not_trimmed(self):
        """**只改落库，不改输入**：`settled.events` 必须原样交回给判定链。"""
        events = [{"event_type": "unauthorized", "mac": "aa", "reason": "uplink_only"},
                  {"event_type": "unauthorized", "mac": "cc", "switch_id": 1,
                   "port_ifindex": 7}]
        settled = self._persist(events)
        self.assertEqual(settled.events, events)
        self.assertEqual(len(settled.events), 2)

    def test_reason_tuple_matches_settlement_output(self):
        """判据串与 `settlement` 的产出逐字一致——那边改字这边就静默失效。"""
        self.assertEqual(set(UNPLACED_REASONS),
                         {"uplink_only", "multi_port_same_switch"})


if __name__ == "__main__":
    unittest.main()
