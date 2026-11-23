"""审计筛选/分页、阻断记录新字段、操作时间线（2026-11-23 批次 2，V7 §8.8）。

**不连设备、不碰达梦**：sqlite 内存库建全量模型，只测查询层与字段映射。
真库上的索引生效与否不在这里验（`sql/dm8/029` 由 `test/apply_sql.py` 执行）。
"""

import json
import unittest
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse import audit_actions
from netpulse.block_records import list_block_records
from netpulse.errors import ApiError
from netpulse.models import AuditLog, Base, BlockRecord, DetectionEvent, Switch
from netpulse.services import list_audits
from netpulse.timeline import switch_timeline

T0 = datetime(2026, 11, 20, 8, 0, 0)


class _Base(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        self.session.add(Switch(id=7, name="sw-7", ip_address="10.0.0.7",
                                vendor="huawei", is_active=True))
        self.session.commit()

    def audit(self, username, action, *, target_type=None, target_id=None,
              detail=None, at=T0):
        row = AuditLog(username=username, action=action, target_type=target_type,
                       target_id=target_id, detail=detail,
                       created_at=at)
        self.session.add(row)
        self.session.commit()
        return row

    def block(self, *, operator, switch_id=7, port=8, at=T0, **kw):
        row = BlockRecord(switch_id=switch_id, port_ifindex=port,
                          port_name=f"GE0/0/{port}", mac_address="aa:bb:cc:dd:ee:01",
                          action_taken=kw.pop("action_taken", "isolate_vlan"),
                          result=kw.pop("result", "success"), operator=operator,
                          created_at=at, **kw)
        self.session.add(row)
        self.session.commit()
        return row


class ActorKindTests(unittest.TestCase):
    def test_prefixes_and_people(self):
        self.assertEqual(audit_actions.actor_kind_of("system:enforce"), "system")
        self.assertEqual(audit_actions.actor_kind_of("cli:cfgbackup"), "cli")
        self.assertEqual(audit_actions.actor_kind_of("client:7"), "client")
        self.assertEqual(audit_actions.actor_kind_of("alice"), "manual")
        # NULL 与空串同样是「人」——反过来把未知前缀当人会藏掉自动动作。
        self.assertEqual(audit_actions.actor_kind_of(None), "manual")


class AuditQueryTests(_Base):
    def test_filters_paginate_and_total(self):
        self.audit("alice", "whitelist.update", at=T0)
        self.audit("bob", "policy.update", at=T0 + timedelta(seconds=1))
        self.audit("system:enforce", "block.apply", target_type="block_record",
                   target_id="9", at=T0 + timedelta(seconds=2))
        self.audit("cli:cfgbackup", "backup.run", at=T0 + timedelta(seconds=3))

        rows, total = list_audits(self.session, actor_kind="manual")
        self.assertEqual(total, 2)
        self.assertEqual({row["username"] for row in rows}, {"alice", "bob"})
        self.assertTrue(all(row["actor_kind"] == "manual" for row in rows))

        rows, total = list_audits(self.session, actor_kind="system")
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["action"], "block.apply")
        self.assertEqual(rows[0]["actor_kind"], "system")

        rows, total = list_audits(self.session, target_type="block_record")
        self.assertEqual((total, len(rows), rows[0]["target_id"]), (1, 1, "9"))

        # `total` 是过滤后全集，`limit` 只影响这一页。
        first, total = list_audits(self.session, limit=2, offset=0)
        second, _ = list_audits(self.session, limit=2, offset=2)
        self.assertEqual(total, 4)
        self.assertEqual(len(first), 2)
        self.assertEqual(len(second), 2)
        self.assertEqual(second[0]["created_at"], "2026-11-20T08:00:01Z")

    def test_time_window_is_inclusive_and_accepts_aware(self):
        self.audit("alice", "a", at=T0)
        self.audit("alice", "b", at=T0 + timedelta(hours=1))
        start = (T0 + timedelta(minutes=30)).replace(tzinfo=None)
        rows, total = list_audits(self.session, since=start)
        self.assertEqual((total, rows[0]["action"]), (1, "b"))
        end = (T0 + timedelta(minutes=30)).replace(tzinfo=None)
        rows, total = list_audits(self.session, until=end)
        self.assertEqual((total, rows[0]["action"]), (1, "a"))

    def test_bad_actor_kind_is_400_not_empty_list(self):
        with self.assertRaises(ApiError) as ctx:
            list_audits(self.session, actor_kind="robot")
        self.assertEqual(ctx.exception.status, 400)


class BlockRecordViewTests(_Base):
    def test_new_record_reads_trigger_and_source_from_audit(self):
        record = self.block(operator=audit_actions.ACTOR_SYSTEM_ENFORCE,
                            snapshot_id=41)
        detail = {
            "request_id": "tok-1", "trigger": "trap_probe",
            "operator_source": "system:isolate_watch",
            "block_record_id": record.id, "snapshot_id": 41,
            "result": "success",
        }
        self.audit(audit_actions.ACTOR_SYSTEM_ENFORCE, "block.apply",
                   target_type="block_record", target_id=str(record.id),
                   detail=json.dumps(detail), at=T0 + timedelta(seconds=5))
        row = list_block_records(self.session)[0]
        self.assertEqual(row["operator_kind"], "system")
        self.assertEqual(row["operator_source"], "system:isolate_watch")
        self.assertEqual(row["trigger"], "trap_probe")
        self.assertEqual(row["related"]["audit_id"], 1)
        self.assertEqual(row["related"]["snapshot_id"], 41)

    def test_latest_audit_wins_for_the_same_record(self):
        record = self.block(operator=audit_actions.ACTOR_SYSTEM_ENFORCE)
        for offset, trigger in ((1, "periodic"), (2, "trap_probe")):
            self.audit(
                audit_actions.ACTOR_SYSTEM_ENFORCE, "block.apply",
                target_type="block_record", target_id=str(record.id),
                detail=json.dumps({"block_record_id": record.id,
                                   "trigger": trigger,
                                   "operator_source": "system:collect"}),
                at=T0 + timedelta(seconds=offset))
        row = list_block_records(self.session)[0]
        self.assertEqual(row["trigger"], "trap_probe")

    def test_legacy_system_row_uses_operator_as_source(self):
        self.block(operator="system:isolate_watch")
        row = list_block_records(self.session)[0]
        self.assertEqual(row["operator_kind"], "system")
        self.assertEqual(row["operator_source"], "system:isolate_watch")
        self.assertIsNone(row["trigger"])
        self.assertIsNone(row["related"]["audit_id"])

    def test_purged_audit_is_unknown_not_absent(self):
        """审计 180 天就清，记录不会；清了之后来源是「不知道」。"""
        self.block(operator=audit_actions.ACTOR_SYSTEM_ENFORCE)
        row = list_block_records(self.session)[0]
        self.assertEqual(row["operator_kind"], "system")
        self.assertIsNone(row["operator_source"])
        self.assertIsNone(row["trigger"])

    def test_manual_row_does_not_fake_a_trigger_source(self):
        self.block(operator="alice")
        row = list_block_records(self.session)[0]
        self.assertEqual(row["operator_kind"], "manual")
        self.assertIsNone(row["operator_source"])

    def test_operator_kind_filter_and_bad_value(self):
        self.block(operator="alice")
        self.block(operator=audit_actions.ACTOR_SYSTEM_ENFORCE, port=9)
        rows = list_block_records(self.session, operator_kind="manual")
        self.assertEqual([row["operator"] for row in rows], ["alice"])
        rows = list_block_records(self.session, operator_kind="system")
        self.assertEqual(len(rows), 1)
        with self.assertRaises(ApiError):
            list_block_records(self.session, operator_kind="robot")


class TimelineTests(_Base):
    def test_merges_three_sources_newest_first(self):
        record = self.block(operator=audit_actions.ACTOR_SYSTEM_ENFORCE,
                            snapshot_id=41, at=T0)
        self.audit(audit_actions.ACTOR_SYSTEM_ENFORCE, "block.apply",
                   target_type="block_record", target_id=str(record.id),
                   detail=json.dumps({"block_record_id": record.id,
                                      "trigger": "trap_probe",
                                      "operator_source": "system:collect"}),
                   at=T0 + timedelta(seconds=5))
        self.session.add(DetectionEvent(
            event_type="isolate_applied", switch_id=7, port_ifindex=8,
            port_name="GE0/0/8", detail="target=3500", created_at=T0 + timedelta(seconds=3)))
        # 不相关的台账事件不许混进来
        self.session.add(DetectionEvent(
            event_type="unauthorized", switch_id=7, port_ifindex=8,
            created_at=T0 + timedelta(seconds=4)))
        self.session.commit()

        data = switch_timeline(self.session, switch_id=7, now=T0)
        self.assertEqual([item["source"] for item in data["items"]],
                         ["audit", "event", "block"])
        self.assertEqual(data["items"][0]["action"], "block.apply")
        self.assertEqual(data["items"][1]["title"], "隔离已生效")
        self.assertEqual(data["items"][2]["block_record_id"], record.id)
        self.assertEqual(data["window_start"], "2026-11-20T08:00:00Z")

    def test_port_filter_narrows_blocks_and_events(self):
        self.block(operator="system:isolate_watch", port=8)
        self.block(operator="system:isolate_watch", port=9,
                   at=T0 + timedelta(seconds=1))
        self.session.add(DetectionEvent(
            event_type="enforce_sent", switch_id=7, port_ifindex=9,
            created_at=T0 + timedelta(seconds=2)))
        self.session.add(DetectionEvent(
            event_type="enforce_sent", switch_id=7, port_ifindex=8,
            created_at=T0 + timedelta(seconds=3)))
        self.session.commit()
        data = switch_timeline(self.session, switch_id=7, port_ifindex=8, now=T0)
        self.assertEqual([item["source"] for item in data["items"]],
                         ["event", "block"])
        self.assertTrue(all(item["port_ifindex"] == 8 for item in data["items"]))

    def test_empty_switch_uses_a_bounded_event_window(self):
        now = T0 + timedelta(days=40)
        self.session.add(DetectionEvent(
            event_type="enforce_failed", switch_id=7, port_ifindex=8,
            created_at=T0))            # 40 天前，落在回退窗口之外
        self.session.commit()
        data = switch_timeline(self.session, switch_id=7, now=now)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["window_start"], "2026-11-30T08:00:00Z")


if __name__ == "__main__":
    unittest.main()