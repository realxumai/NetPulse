"""自动动作审计与 180 天清理（2026-11-23，批次 1）。**不连库。**"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from unittest import mock

from netpulse import audit_actions
from netpulse.enforce_plan import Decision
from netpulse.models import AuditLog, TaskRun

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)


class FakeSavepoint:
    def __init__(self, session):
        self.session = session
        self.snapshot = list(session.added)
        self.committed = False

    def commit(self):
        self.committed = True

    def rollback(self):
        self.session.added = list(self.snapshot)


class FakeSession:
    """够 `record_block_apply` / `run_audit_purge` 用的最小会话。"""

    def __init__(self, *, fail_flush=False, fail_execute=False):
        self.added = []
        self.fail_flush = fail_flush
        self.fail_execute = fail_execute
        self.rolled_back = False
        self.savepoints = []

    def begin_nested(self):
        savepoint = FakeSavepoint(self)
        self.savepoints.append(savepoint)
        return savepoint

    def add(self, row):
        self.added.append(row)

    def flush(self):
        if self.fail_flush:
            raise RuntimeError("audit insert failed")

    def execute(self, _stmt):
        if self.fail_execute:
            raise RuntimeError("delete failed")

        class Result:
            rowcount = 3

        return Result()

    def rollback(self):
        self.rolled_back = True


def item(**kw):
    data = dict(
        switch_id=3172, port_ifindex=8, port_name="GigabitEthernet0/0/2",
        mac="24:97:ed:1b:d3:29", policy_id=454, action_taken="isolate_vlan",
        result="success", reason="", commands=(
            "interface GigabitEthernet0/0/2", "port default vlan 3500"),
        snapshot_id=612, block_record_id=557,
    )
    data.update(kw)
    return data


class RecordBlockApplyTests(unittest.TestCase):
    def test_success_writes_one_block_apply_with_full_detail(self):
        session = FakeSession()
        error = audit_actions.record_block_apply(
            session, item(), block_record_id=557,
            operator_source="system:collect", trigger="trap_probe",
            request_id="1795-abc", now=NOW)
        self.assertIsNone(error)
        self.assertEqual(len(session.added), 1)
        row = session.added[0]
        self.assertIsInstance(row, AuditLog)
        self.assertEqual(row.action, audit_actions.ACTION_BLOCK_APPLY)
        self.assertEqual(row.username, audit_actions.ACTOR_SYSTEM_ENFORCE)
        self.assertEqual(row.target_type, "block_record")
        self.assertEqual(row.target_id, "557")
        self.assertIsNone(row.ip_source)
        detail = json.loads(row.detail)
        for key in ("request_id", "trigger", "policy_id", "block_record_id",
                    "mac_address", "switch_id", "port_ifindex", "port_name",
                    "action_taken", "commands", "snapshot_id", "result",
                    "operator_source"):
            self.assertIn(key, detail)
        self.assertEqual(detail["trigger"], "trap_probe")
        self.assertEqual(detail["operator_source"], "system:collect")
        self.assertEqual(detail["commands"][-1], "port default vlan 3500")

    def test_failed_writes_block_apply_failed(self):
        session = FakeSession()
        error = audit_actions.record_block_apply(
            session, item(result="failed", reason="readback_mismatch",
                          block_record_id=None),
            block_record_id=558, operator_source="system:collect",
            trigger="periodic", request_id="tok", now=NOW)
        self.assertIsNone(error)
        row = session.added[0]
        self.assertEqual(row.action, audit_actions.ACTION_BLOCK_APPLY_FAILED)
        self.assertEqual(json.loads(row.detail)["reason"], "readback_mismatch")

    def test_degraded_is_recorded_as_apply_not_failure(self):
        """降级已废除；若历史枚举出现，口径必须与 outcome_events 一致（成功类）。"""
        session = FakeSession()
        audit_actions.record_block_apply(
            session, item(result="degraded"), block_record_id=559,
            operator_source="system:collect", now=NOW)
        self.assertEqual(session.added[0].action,
                         audit_actions.ACTION_BLOCK_APPLY)
        self.assertEqual(json.loads(session.added[0].detail)["result"],
                         "degraded")

    def test_non_apply_results_are_not_audited(self):
        for result in ("dry_run", "skipped", None):
            session = FakeSession()
            self.assertIsNone(audit_actions.record_block_apply(
                session, item(result=result), block_record_id=None,
                operator_source="system:collect", now=NOW))
            self.assertEqual(session.added, [], result)

    def test_audit_failure_rolls_back_only_the_savepoint(self):
        """本批最关键的回归：审计写失败不许把阻断记录一起带走。"""
        session = FakeSession(fail_flush=True)
        # 事务里先有一行「业务数据」（模拟 block_records）
        business = object()
        session.add(business)
        error = audit_actions.record_block_apply(
            session, item(), block_record_id=557,
            operator_source="system:collect", now=NOW)
        self.assertIn("audit insert failed", error)
        self.assertTrue(session.savepoints[0].committed is False)
        # savepoint 回滚后，savepoint 之前的那行业务数据仍在 session 里
        self.assertIn(business, session.added)

    def test_same_request_and_record_written_once(self):
        session = FakeSession()
        seen = set()
        first = audit_actions.record_block_apply(
            session, item(), block_record_id=557,
            operator_source="system:collect", request_id="tok",
            now=NOW, seen=seen)
        second = audit_actions.record_block_apply(
            session, item(), block_record_id=557,
            operator_source="system:collect", request_id="tok",
            now=NOW, seen=seen)
        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual(len(session.added), 1)
        # 换一轮（新 request_id）必须再写一条：漂移后重下发是新动作
        third = audit_actions.record_block_apply(
            session, item(), block_record_id=557,
            operator_source="system:collect", request_id="tok2",
            now=NOW, seen=seen)
        self.assertIsNone(third)
        self.assertEqual(len(session.added), 2)


class PurgeTests(unittest.TestCase):
    def test_purge_writes_task_run_even_with_zero_deleted(self):
        session = FakeSession()

        class Result:
            rowcount = 0

        session.execute = lambda _stmt: Result()
        out = audit_actions.run_audit_purge(session, now=NOW, clock=lambda: NOW)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["deleted"], 0)
        runs = [r for r in session.added if isinstance(r, TaskRun)]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].task_name, audit_actions.TASK_PURGE)
        self.assertEqual(runs[0].status, "ok")
        self.assertEqual(audit_actions.RETENTION_DAYS, 180)

    def test_purge_failure_is_contained_and_recorded(self):
        session = FakeSession(fail_execute=True)
        out = audit_actions.run_audit_purge(session, now=NOW, clock=lambda: NOW)
        self.assertEqual(out["status"], "failed")
        self.assertIn("delete failed", out["error"])
        self.assertTrue(session.rolled_back)
        runs = [r for r in session.added if isinstance(r, TaskRun)]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].status, "failed")


class PayloadTests(unittest.TestCase):
    def test_payload_carries_round_identity_across_the_queue(self):
        from netpulse import enforce_service

        decision = Decision(
            mac="aa:bb:cc:dd:ee:01", switch_id=3172, port_ifindex=8,
            port_name="GE0/0/2", port_role="user", kind="enqueue",
            reason="queued", policy_id=454, requested_action="isolate_vlan",
            action_taken="isolate_vlan")
        payload = enforce_service.decision_payload(
            decision, firmware="V200R024C00SPC500",
            request_id="1795-abc", trigger="trap_probe")
        self.assertEqual(payload["request_id"], "1795-abc")
        self.assertEqual(payload["trigger"], "trap_probe")


if __name__ == "__main__":
    unittest.main()