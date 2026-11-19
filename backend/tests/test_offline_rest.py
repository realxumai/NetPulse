"""不连接交换机的下一批：端口分类、健康度、绑定、快照、路径、注入。"""

import json
import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from netpulse.binding_rules import binding_violation_events
from netpulse.collect_columns import parse_if_table, parse_lldp, port_kind, svi_vlan_id
from netpulse.collect_health import is_collect_stale
from netpulse.false_positive import consecutive_false_positives
from netpulse.inform_engine import inform_engine_ok
from netpulse.load_inject import classify_durations, host_lock_wait
from netpulse.policies import scope_key_for
from netpulse.portname import is_aggregate_port
from netpulse.settlement import Sighting
from netpulse.snapshots import snapshot_from_cli
from netpulse.trunk_path import uplink_plan
from netpulse.wizard import nearest_rank_p95

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "test" / "2026-10-16-p0-raw-varbinds" / "raw" / "20261016-090617-822.json"
LCB = ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95_lcb20.json"
NOW = datetime(2026, 10, 17, 9, 0, 0)


class ColumnKindTests(unittest.TestCase):
    def test_822_splits_ports_and_svis(self):
        blob = json.loads(RAW.read_text(encoding="utf-8"))["columns"]
        rows = parse_if_table(blob)
        kinds = {port_kind(row["port_name"]) for row in rows}
        self.assertIn("port", kinds)
        self.assertIn("svi", kinds)
        self.assertEqual(svi_vlan_id("Vlanif241"), 241)
        self.assertIsNone(svi_vlan_id("NULL0"))
        self.assertEqual(port_kind("InLoopBack0"), "skip")
        neighbors = parse_lldp(blob)
        self.assertTrue(any(item["remote_port_id"] for item in neighbors)
                        or any(item["remote_port_unrecognized"] for item in neighbors))

    def test_aggregate_ports_are_their_own_kind(self):
        """聚合口要进端口表（`aggregate`），否则判定层连它的名字都拿不到。

        见 V7 §4.5 与 `netpulse/portname.py`：2895 的 `Eth-Trunk1` 上压着 218 个 MAC，
        口径为 `skip` 时端口表没有这一行 → `role=unknown` → 被当成终端位置。
        """
        self.assertEqual(port_kind("Eth-Trunk1"), "aggregate")
        self.assertEqual(port_kind("Bridge-Aggregation12"), "aggregate")
        # 子接口同样是干道上的逻辑口
        self.assertEqual(port_kind("Eth-Trunk1.100"), "aggregate")
        # 物理口与 Vlanif 的旧口径不能跟着变
        self.assertEqual(port_kind("GigabitEthernet0/0/5"), "port")
        self.assertEqual(port_kind("10GE1/0/1"), "port")
        self.assertEqual(port_kind("Vlanif179"), "svi")
        # 名字没带编号的不是接口名，不猜
        self.assertEqual(port_kind("Eth-Trunk"), "skip")
        self.assertTrue(is_aggregate_port("Eth-Trunk1"))
        self.assertFalse(is_aggregate_port(None))
        self.assertFalse(is_aggregate_port("GE0/0/1"))


class RuleTests(unittest.TestCase):
    def test_stale_needs_a_previous_success(self):
        # 阈值是 2×P。这里显式固定 P=60，才钉得住「119 不 stale / 121 stale」
        # 这对边界；否则产品默认周期从 60 改成 90 后会把它悄悄改写成 179/181（§30.27）。
        self.assertFalse(is_collect_stale(None, NOW, period_sec=60))
        self.assertFalse(is_collect_stale(NOW - timedelta(seconds=119), NOW, period_sec=60))
        self.assertTrue(is_collect_stale(NOW - timedelta(seconds=121), NOW, period_sec=60))

    def test_binding_off_port_alerts_without_a_block(self):
        sightings = [Sighting(7, 8, "GE0/0/8", "user", "00:16:31:d9:64:ee")]
        events = binding_violation_events(
            sightings,
            [{"mac": "00:16:31:d9:64:ee", "switch_id": 7, "port_ifindex": 6}],
            success_ids={7},
        )
        self.assertEqual(events[0]["event_type"], "binding_violation")
        self.assertNotIn("shutdown", events[0]["detail"])

    def test_false_positive_streak_breaks_on_a_real_success(self):
        class Row:
            def __init__(self, flag):
                self.result = "success"
                self.is_false_positive = flag

        self.assertEqual(consecutive_false_positives([Row(True), Row(True), Row(False)]), 2)
        self.assertEqual(consecutive_false_positives([Row(True), Row(True), Row(True)]), 3)

    def test_snapshot_leaves_absent_fields_empty(self):
        text = "interface GigabitEthernet0/0/1\n description uplink\n"
        snap = snapshot_from_cli(
            text, switch_id=7, port_ifindex=1, port_name="GE0/0/1",
            port_role="uplink", reason="before_enforce", now=NOW,
        )
        self.assertIsNone(snap.admin_status)
        self.assertIsNone(snap.link_type)
        self.assertIsNone(snap.access_vlan)
        self.assertEqual(snap.port_role, "uplink")

    def test_remote_vlan_precheck_stays_unknown(self):
        edges = [
            (1, 2, NOW),
            (2, 3, NOW),
            (1, 3, NOW - timedelta(hours=2)),
        ]
        plan = uplink_plan(edges, 1, {1, 3}, now=NOW)
        self.assertEqual(plan["precheck"], "unknown")
        self.assertEqual(plan["reason"], "egress_unsampled")
        self.assertEqual(plan["paths"], [[1, 2, 3]])
        # 读到放行位图之后才会给出 pass；没读的一律停在 unknown（见 test_vlan_egress）
        read = uplink_plan(edges, 1, {1, 3}, now=NOW,
                           edge_verdicts={(1, 2): "pass", (2, 3): "pass"})
        self.assertEqual(read["precheck"], "pass")
        local = uplink_plan([], 1, {1}, now=NOW)
        self.assertEqual(local["precheck"], "pass")

    def test_inform_engine_rejects_a_wrong_id(self):
        local = b"\x80\x00"
        self.assertTrue(inform_engine_ok(None, local))
        self.assertTrue(inform_engine_ok(local, local))
        self.assertFalse(inform_engine_ok(b"\x01", local))

    def test_injected_timeout_and_recorded_p95_fit_under_60s(self):
        judged = classify_durations({1: 55.67, 2: 61.0})
        self.assertEqual(judged["timeout_ids"], [2])
        wait, release = host_lock_wait(10.0, 4.0, 3.0)
        self.assertEqual(wait, 6.0)
        self.assertEqual(release, 13.0)
        payload = json.loads(LCB.read_text(encoding="utf-8"))
        peaks = []
        for item in payload["switches"]:
            samples = [float(value) for value in item.get("samples") or []]
            if samples:
                peaks.append(nearest_rank_p95(samples))
        self.assertLessEqual(max(peaks), 60.0)

    def test_disabled_policy_clears_scope_key(self):
        self.assertEqual(scope_key_for("global", None, None, True), "global")
        self.assertIsNone(scope_key_for("global", None, None, False))
        self.assertEqual(scope_key_for("port", 7, 6, True), "port:7:6")


class ReplayDmTests(unittest.TestCase):
    def test_822_columns_create_ports_on_dm(self):
        try:
            from sqlalchemy import select, text
            from sqlalchemy.orm import Session

            from netpulse.collect_worker import apply_side_columns
            from netpulse.db import make_engine
            from netpulse.dm_dialect import DMDialect  # noqa: F401
            from netpulse.models import Switch, SwitchPort, SwitchSvi

            password = os.environ.get("NETPULSE_PASSWORD")
            if not password:
                path = Path(__file__).resolve().parents[2] / "dm8" / "netpulse.pwd"
                if not path.is_file():
                    self.skipTest("no dm password")
                password = path.read_text(encoding="utf-8").strip()
            engine = make_engine(password)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1 FROM DUAL"))
        except Exception as exc:
            self.skipTest(exc.__class__.__name__)
        blob = json.loads(RAW.read_text(encoding="utf-8"))["columns"]
        with Session(engine) as session:
            try:
                switch = Switch(
                    name="replay-822",
                    ip_address="198.51.100.82",
                    vendor="huawei",
                    is_active=True,
                )
                session.add(switch)
                session.flush()
                report = apply_side_columns(session, switch.id, blob, now=NOW)
                ports = list(session.scalars(select(SwitchPort).where(SwitchPort.switch_id == switch.id)))
                svis = list(session.scalars(select(SwitchSvi).where(SwitchSvi.switch_id == switch.id)))
                self.assertGreater(report["if_rows"], 0)
                self.assertGreater(len(ports), 0)
                self.assertTrue(all(row.role == "unknown" for row in ports))
                # 822 的原文里有 PVID。没读到 port link-type 时这三列必须保持空。
                self.assertTrue(all(row.link_type is None for row in ports))
                self.assertTrue(all(row.access_vlan is None for row in ports))
                self.assertTrue(all(row.native_vlan is None for row in ports))
                self.assertIn(241, {row.vlan_id for row in svis})
            finally:
                session.rollback()
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
