"""`enforce_service` 的离线判据。**不连设备、不碰数据库。**

整条链的「设备交互」用一个假通道替换（与 `test_enforce_exec` 同一手法），
落库用 `FakeSession` 记录 `add()` 的顺序——顺序本身就是判据：
**快照必须先于 `block_records`**（V7 §5.6 第 3 条）。

真机字段（`CFG_BEFORE` / `CFG_AFTER_SHUTDOWN` / `ECHO_FIRST`）来自
`test_enforce_exec.py` 的 2026-10-17 留档，这里只抄必要的一段。
"""

import json
import unittest
from datetime import datetime

from netpulse.enforce_plan import Decision
from netpulse.enforce_service import (
    EnforceContext,
    decision_from_payload,
    decision_payload,
    drift_events,
    load_block_effect,
    merge_block_record,
    outcome_events,
    run_enforce,
)
from netpulse.models import AuditLog, BlockRecord, PortConfigSnapshot

NOW = datetime(2026, 10, 20, 12, 0, 0)
PORT = "GigabitEthernet0/0/9"
MAC = "aa:bb:cc:dd:ee:01"
FW_26 = "V200R010C00SPC600"

CFG_BEFORE = """#
interface GigabitEthernet0/0/9
 port link-type access
 port default vlan 321
#
return"""

CFG_AFTER_SHUTDOWN = """#
interface GigabitEthernet0/0/9
 shutdown
 port link-type access
 port default vlan 321
#
return"""

CFG_AFTER_ISOLATE = """#
interface GigabitEthernet0/0/9
 port link-type access
 port default vlan 177
#
return"""

ECHO_FIRST = """system-view
Enter system view, return user view with Ctrl+Z.
[dev]interface GigabitEthernet0/0/9
[dev-GigabitEthernet0/0/9]shutdown
[dev-GigabitEthernet0/0/9]return
<dev>"""


class FakeChannel:
    """按调用顺序喂配置原文，并记录下发过的命令。"""

    def __init__(self, configs, *, feedback=ECHO_FIRST,
                 oper_line="Interface PHY Protocol\nGE0/0/9  up  up"):
        self.configs = list(configs)
        self.feedback = feedback
        self.oper_line = oper_line
        self.sent = []

    def read_port_config(self, port_name):
        return self.configs.pop(0) if self.configs else CFG_BEFORE

    def send_config(self, port_name, command):
        self.sent.append(command)
        return self.feedback

    def read_port_oper_line(self, port_name):
        return self.oper_line

    def read_ip_interface_brief(self):
        return ""

    def read_vlan(self, vlan_id):
        return ""


class _Scalars:
    def __init__(self, rows):
        self._rows = list(rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class FakeSession:
    """只实现 `merge_block_record` 与审计 savepoint 用到的方法。"""

    class _Savepoint:
        def commit(self):
            return None

        def rollback(self):
            return None

    def __init__(self, existing=None):
        self.existing = existing
        self.added = []
        self._next = 100

    def scalars(self, _stmt):
        return _Scalars([self.existing] if self.existing is not None else [])

    def add(self, row):
        self._next += 1
        row.id = self._next
        self.added.append(row)

    def flush(self):
        return None

    def begin_nested(self):
        return self._Savepoint()


def decision(action="shutdown", **kw):
    data = dict(
        mac=MAC, switch_id=3172, port_ifindex=13, port_name=PORT, port_role="user",
        kind="enqueue", reason="queued", policy_id=1,
        requested_action=action, action_taken=action,
    )
    data.update(kw)
    return Decision(**data)


def context(**kw):
    data = dict(session=FakeSession(), open_blocks={}, firmware_by_switch={3172: FW_26},
                operator="test", now=NOW, dry_run=False)
    data.update(kw)
    return EnforceContext(**data)


class BlockEffectTests(unittest.TestCase):
    """§5.2 第 5 条：阻断效果怎么从采集到的运行态读出来。"""

    class Port:
        def __init__(self, admin_status=None, access_vlan=None, pvid=None,
                     pvid_observed_at=None):
            self.admin_status = admin_status
            self.access_vlan = access_vlan
            self.pvid = pvid
            self.pvid_observed_at = pvid_observed_at

    def test_shutdown_reads_admin_status(self):
        record = BlockRecord(action_taken="shutdown", result="success", released=False)
        ports = {(1, 7): self.Port(admin_status="down")}
        self.assertEqual(load_block_effect({(1, 7): record}, ports), {(1, 7): True})
        ports = {(1, 7): self.Port(admin_status="up")}
        self.assertEqual(load_block_effect({(1, 7): record}, ports), {(1, 7): False})

    def test_isolate_reads_live_pvid_not_access_vlan(self):
        """2026-11-19 P3：隔离效果**只认实时 PVID**。`access_vlan` 是配置备份值，
        隔离下发后不回写，拿它判会永远判错。"""
        from datetime import datetime

        now = datetime(2026, 11, 19, 12, 0, 0)
        record = BlockRecord(action_taken="isolate_vlan", result="success", released=False,
                             original_vlan=321, isolate_vlan_id=3500,
                             cmd_sent="port default vlan 3500")
        # PVID == 目标 → 仍在隔离
        self.assertEqual(
            load_block_effect(
                {(1, 7): record},
                {(1, 7): self.Port(access_vlan=321, pvid=3500, pvid_observed_at=now)},
                now=now, period_sec=90), {(1, 7): True})
        # PVID 已回原 VLAN 且新鲜 → 漂移（False）
        self.assertEqual(
            load_block_effect(
                {(1, 7): record},
                {(1, 7): self.Port(access_vlan=321, pvid=321, pvid_observed_at=now)},
                now=now, period_sec=90), {(1, 7): False})
        # PVID 读不到 / 超龄 / 目标不可知 → None（未知），不是 False
        self.assertEqual(
            load_block_effect({(1, 7): record}, {(1, 7): self.Port()},
                              now=now, period_sec=90), {(1, 7): None})
        self.assertEqual(
            load_block_effect(
                {(1, 7): record},
                {(1, 7): self.Port(pvid=321, pvid_observed_at=datetime(2026, 11, 19, 11, 0, 0))},
                now=now, period_sec=90), {(1, 7): None})
        legacy = BlockRecord(action_taken="isolate_vlan", result="success", released=False,
                             original_vlan=321, cmd_sent="no target here")
        self.assertEqual(
            load_block_effect({(1, 7): legacy},
                              {(1, 7): self.Port(pvid=321, pvid_observed_at=now)},
                              now=now), {(1, 7): None})

    def test_legacy_isolate_target_is_parsed_from_cmd_sent(self):
        from datetime import datetime

        now = datetime(2026, 11, 19, 12, 0, 0)
        legacy = BlockRecord(action_taken="isolate_vlan", result="success", released=False,
                             cmd_sent="port default vlan 177")
        self.assertEqual(
            load_block_effect({(1, 7): legacy},
                              {(1, 7): self.Port(pvid=177, pvid_observed_at=now)},
                              now=now, period_sec=90), {(1, 7): True})

    def test_missing_port_or_column_counts_as_still_blocked(self):
        """看不到就按「仍在阻断」。**反过来会每轮重复下发同一条命令。**"""
        record = BlockRecord(action_taken="shutdown", result="success", released=False)
        self.assertEqual(load_block_effect({(1, 7): record}, {}), {(1, 7): True})
        self.assertEqual(
            load_block_effect({(1, 7): record}, {(1, 7): self.Port(admin_status=None)}),
            {(1, 7): True})


class RunEnforceTests(unittest.TestCase):
    def test_dry_run_reports_commands_and_writes_nothing(self):
        session = FakeSession()
        ch = FakeChannel([CFG_BEFORE])
        out = run_enforce([decision()], channel_for=lambda _sid: ch,
                          context=context(session=session, dry_run=True))
        self.assertEqual(out["mode"], "dry_run")
        self.assertEqual(out["dry_run"], 1)
        self.assertIn("shutdown", out["results"][0]["commands"])
        self.assertEqual(ch.sent, [])          # 一条命令都没发
        self.assertEqual(session.added, [])    # 一行都没写

    def test_apply_writes_snapshot_before_the_block_record(self):
        session = FakeSession()
        ch = FakeChannel([CFG_BEFORE, CFG_AFTER_SHUTDOWN])
        out = run_enforce([decision()], channel_for=lambda _sid: ch, context=context(session=session))
        self.assertEqual(out["sent"], 1)
        # 2026-11-23：成功下发后追加一条自动审计
        self.assertEqual([type(row) for row in session.added],
                         [PortConfigSnapshot, BlockRecord, AuditLog])
        record = session.added[-2]
        self.assertEqual(record.result, "success")
        self.assertFalse(record.released)
        self.assertEqual(record.operator, "system:enforce")
        self.assertEqual(record.snapshot_id, session.added[0].id)
        self.assertEqual(out["results"][0]["block_record_id"], record.id)
        audit = session.added[-1]
        self.assertEqual(audit.action, "block.apply")
        self.assertEqual(audit.username, "system:enforce")
        self.assertEqual(json.loads(audit.detail)["block_record_id"], record.id)

    def test_existing_unreleased_record_is_updated_not_duplicated(self):
        """同一端口只留一条未释放成功记录：**合并，不是再插一条**。"""
        existing = BlockRecord(id=9, switch_id=3172, port_ifindex=13, result="success",
                               released=False, snapshot_id=4, created_at=NOW)
        session = FakeSession(existing=existing)
        ch = FakeChannel([CFG_BEFORE, CFG_AFTER_SHUTDOWN])
        out = run_enforce([decision()], channel_for=lambda _sid: ch, context=context(session=session))
        self.assertEqual([type(row) for row in session.added],
                         [PortConfigSnapshot, AuditLog])
        self.assertEqual(existing.snapshot_id, session.added[0].id)
        self.assertEqual(out["results"][0]["block_record_id"], 9)
        self.assertEqual(out["results"][0]["result"], "success")
        # 同一记录被「再次下发」也要有一条新的审计（新一轮，新 request_id）
        self.assertEqual(session.added[1].action, "block.apply")

    def test_channel_failure_leaves_a_failed_row_and_does_not_raise(self):
        session = FakeSession()

        def boom(_switch_id):
            raise RuntimeError("SSH 凭证缺失")

        out = run_enforce([decision()], channel_for=boom, context=context(session=session))
        self.assertEqual(out["failed"], 1)
        self.assertEqual(out["results"][0]["reason"], "channel_failed")
        rows = [r for r in session.added if isinstance(r, BlockRecord)]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.result, "failed")
        self.assertTrue(row.released)      # 失败不进「待解除」列表
        self.assertIsNone(row.snapshot_id)
        audits = [r for r in session.added if isinstance(r, AuditLog)]
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0].action, "block.apply_failed")
        self.assertEqual(audits[0].target_id, str(row.id))

    def test_already_blocked_does_not_call_the_channel(self):
        called = []
        ctx = context(open_blocks={(3172, 13): object()})
        out = run_enforce([decision()], channel_for=lambda sid: called.append(sid),
                          context=ctx)
        self.assertEqual(out["results"][0]["reason"], "already_blocked")
        self.assertEqual(called, [])
        self.assertEqual(ctx.session.added, [])


class MergeRecordTests(unittest.TestCase):
    def test_created_at_is_not_rewritten_on_reblock(self):
        """重下发不改第一次阻断的时间，只把 `snapshot_id` 指向新快照。"""
        original = datetime(2026, 10, 19, 8, 0, 0)
        existing = BlockRecord(id=9, switch_id=1, port_ifindex=7, result="success",
                               released=False, snapshot_id=4, created_at=original)
        session = FakeSession(existing=existing)
        merge_block_record(session, {
            "switch_id": 1, "port_ifindex": 7, "policy_id": 2, "mac_address": MAC,
            "port_name": PORT, "action_taken": "shutdown", "cmd_sent": "shutdown",
            "original_vlan": None, "snapshot_id": 5, "result": "success",
            "operator": "test", "ticket_id": None, "released": False,
        }, now=NOW)
        self.assertEqual(existing.created_at, original)
        self.assertEqual(existing.snapshot_id, 5)
        self.assertEqual(session.added, [])


class DriftEventTests(unittest.TestCase):
    def test_detail_starts_with_snapshot_id_so_it_can_be_deduped(self):
        class Plan:
            decisions = [Decision(mac=MAC, switch_id=1, port_ifindex=7, port_name=PORT,
                                  port_role="user", kind="drift", reason="block_drift",
                                  requested_action="shutdown")]

        record = BlockRecord(snapshot_id=42, action_taken="shutdown")
        events = drift_events(Plan, open_blocks={(1, 7): record})
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "block_drift")
        self.assertTrue(events[0]["detail"].startswith("snapshot_id=42 "))
        self.assertIn("记录保持未释放", events[0]["detail"])

    def test_non_drift_decisions_do_not_produce_events(self):
        class Plan:
            decisions = [decision()]

        self.assertEqual(drift_events(Plan, open_blocks={}), [])


class OutcomeEventTests(unittest.TestCase):
    def test_sent_dry_run_and_failed_have_distinct_event_types(self):
        events = outcome_events({"results": [
            {"result": "success", "action_taken": "shutdown", "snapshot_id": 3,
             "block_record_id": 8, "mac": MAC, "switch_id": 1, "port_ifindex": 7,
             "port_name": PORT, "requested_action": "shutdown"},
            {"result": "dry_run", "commands": ("shutdown",), "mac": MAC, "switch_id": 1,
             "port_ifindex": 7, "port_name": PORT},
            {"result": "failed", "reason": "readback_unchanged", "detail": "x",
             "mac": MAC, "switch_id": 1, "port_ifindex": 7, "port_name": PORT},
        ]})
        self.assertEqual([item["event_type"] for item in events],
                         ["enforce_sent", "enforce_dry_run", "enforce_failed"])

    def test_already_blocked_is_skipped_with_a_trace(self):
        # §30.27：正常跳过不是失败，留 enforce_skipped 一条痕，不发 enforce_failed。
        events = outcome_events({"results": [
            {"result": "skipped", "reason": "already_blocked", "detail": "",
             "mac": MAC, "switch_id": 1, "port_ifindex": 7, "port_name": PORT}]})
        self.assertEqual([item["event_type"] for item in events], ["enforce_skipped"])

    def test_a_refused_action_is_recorded_as_failed_with_the_reason(self):
        """**停用的动作也要留痕**：它不写 `block_records`，但要有一条 `enforce_failed`。

        事后只看告警行要能看出「这条策略配的动作已经被停用」，
        而不是「设备没理我们」。
        """
        events = outcome_events({"results": [
            {"result": "failed", "reason": "action_disabled",
             "detail": "动作 'isolate_vlan' 已停用（V7 §5.2），未下发任何命令",
             "action_taken": "", "requested_action": "isolate_vlan",
             "snapshot_id": None, "block_record_id": None,
             "mac": MAC, "switch_id": 1, "port_ifindex": 7, "port_name": PORT}]})
        self.assertEqual([item["event_type"] for item in events], ["enforce_failed"])
        self.assertIn("action_disabled", events[0]["detail"])


class PayloadTests(unittest.TestCase):
    def test_round_trip_keeps_the_fields_the_executor_needs(self):
        payload = decision_payload(decision(), firmware=FW_26)
        restored = decision_from_payload(payload)
        self.assertEqual(restored.mac, MAC)
        self.assertEqual(restored.switch_id, 3172)
        self.assertEqual(restored.port_ifindex, 13)
        self.assertEqual(restored.port_name, PORT)
        self.assertEqual(restored.kind, "enqueue")
        self.assertEqual(restored.requested_action, "shutdown")
        self.assertEqual(payload["firmware"], FW_26)
        # ★ 隔离 VLAN 不再进 payload（`isolate_vlan` 已退场，2026-10-21）
        self.assertNotIn("isolate_vlan_id", payload)


class IsolateExecutionTests(unittest.TestCase):
    """2026-11-19 P3：隔离动作执行链。固件白名单之外一条命令都不发。"""

    def test_isolate_sends_pvid_change_and_records_target(self):
        session = FakeSession()
        ch = FakeChannel([CFG_BEFORE, CFG_AFTER_ISOLATE], feedback="")
        out = run_enforce(
            [decision("isolate_vlan", target_vlan=177)],
            channel_for=lambda _sid: ch,
            context=context(session=session, firmware_by_switch={3172: FW_26}))
        item = out["results"][0]
        self.assertEqual(item["result"], "success")
        self.assertEqual(item["action_taken"], "isolate_vlan")
        self.assertEqual(ch.sent, ["port default vlan 177"])
        record = next(row for row in session.added if isinstance(row, BlockRecord))
        self.assertEqual(record.result, "success")
        self.assertEqual(record.action_taken, "isolate_vlan")
        self.assertEqual(record.original_vlan, 321)
        self.assertEqual(record.isolate_vlan_id, 177)

    def test_isolate_without_target_sends_nothing(self):
        session = FakeSession()
        ch = FakeChannel([CFG_BEFORE])
        out = run_enforce([decision("isolate_vlan", target_vlan=None)],
                          channel_for=lambda _sid: ch,
                          context=context(session=session))
        item = out["results"][0]
        self.assertEqual(item["result"], "failed")
        self.assertEqual(item["reason"], "bad_vlan")
        self.assertEqual(ch.sent, [])
        records = [r for r in session.added if isinstance(r, BlockRecord)]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].result, "failed")
        audits = [r for r in session.added if isinstance(r, AuditLog)]
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0].action, "block.apply_failed")

    def test_isolate_requires_tested_firmware(self):
        ch = FakeChannel([CFG_BEFORE])
        out = run_enforce([decision("isolate_vlan", target_vlan=177)],
                          channel_for=lambda _sid: ch,
                          context=context(firmware_by_switch={3172: "V200R019C00SPC500"}))
        item = out["results"][0]
        self.assertEqual(item["result"], "failed")
        self.assertEqual(item["reason"], "firmware_not_tested")
        self.assertEqual(ch.sent, [])

    def test_isolate_refuses_carried_or_gateway_vlan(self):
        class Carried(FakeChannel):
            def read_vlan(self, vlan_id):
                return "177 common TG:GE0/0/8(U)"

        class Gateway(FakeChannel):
            def read_ip_interface_brief(self):
                return "Vlanif177 192.127.177.251/24 up up"

        for channel, reason in ((Carried([CFG_BEFORE]), "vlan_carried"),
                                (Gateway([CFG_BEFORE]), "vlan_has_gateway")):
            with self.subTest(reason=reason):
                out = run_enforce([decision("isolate_vlan", target_vlan=177)],
                                  channel_for=lambda _sid, c=channel: c,
                                  context=context())
                self.assertEqual(out["results"][0]["reason"], reason)
                self.assertEqual(channel.sent, [])

    def test_isolate_link_down_is_failure(self):
        ch = FakeChannel([CFG_BEFORE, CFG_AFTER_ISOLATE], feedback="",
                         oper_line="GE0/0/9  *down  down")
        out = run_enforce([decision("isolate_vlan", target_vlan=177)],
                          channel_for=lambda _sid: ch, context=context())
        item = out["results"][0]
        self.assertEqual(item["result"], "failed")
        self.assertEqual(item["reason"], "link_down_after_isolate")


if __name__ == "__main__":
    unittest.main()
