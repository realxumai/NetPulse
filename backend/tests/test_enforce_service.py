"""`enforce_service` 的离线判据。**不连设备、不碰数据库。**

整条链的「设备交互」用一个假通道替换（与 `test_enforce_exec` 同一手法），
落库用 `FakeSession` 记录 `add()` 的顺序——顺序本身就是判据：
**快照必须先于 `block_records`**（V7 §5.6 第 3 条）。

真机字段（`CFG_BEFORE` / `CFG_AFTER_SHUTDOWN` / `ECHO_FIRST`）来自
`test_enforce_exec.py` 的 2026-10-17 留档，这里只抄必要的一段。
"""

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
from netpulse.models import BlockRecord, PortConfigSnapshot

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
    """只实现 `merge_block_record` 用到的三个方法。"""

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
                isolate_vlan_by_policy={1: 177}, operator="test",
                now=NOW, dry_run=False)
    data.update(kw)
    return EnforceContext(**data)


def precheck_ok(vlan_id=177, *, now=NOW):
    """一份「预检通过且没过期的」三列。§5.5：isolate_vlan 之前必须齐。"""
    return {"status": "pass", "time": now, "vlan_id": vlan_id}


class BlockEffectTests(unittest.TestCase):
    """§5.2 第 5 条：阻断效果怎么从采集到的运行态读出来。"""

    class Port:
        def __init__(self, admin_status=None, access_vlan=None):
            self.admin_status = admin_status
            self.access_vlan = access_vlan

    def test_shutdown_reads_admin_status(self):
        record = BlockRecord(action_taken="shutdown", result="success", released=False)
        ports = {(1, 7): self.Port(admin_status="down")}
        self.assertEqual(load_block_effect({(1, 7): record}, ports), {(1, 7): True})
        ports = {(1, 7): self.Port(admin_status="up")}
        self.assertEqual(load_block_effect({(1, 7): record}, ports), {(1, 7): False})

    def test_isolate_reads_the_target_vlan_from_the_sent_command(self):
        record = BlockRecord(action_taken="isolate_vlan", result="success", released=False,
                             original_vlan=321, cmd_sent="port default vlan 177")
        self.assertEqual(
            load_block_effect({(1, 7): record}, {(1, 7): self.Port(access_vlan=177)}),
            {(1, 7): True})
        # 回到原 VLAN = 漂移
        self.assertEqual(
            load_block_effect({(1, 7): record}, {(1, 7): self.Port(access_vlan=321)}),
            {(1, 7): False})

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
        self.assertEqual([type(row) for row in session.added],
                         [PortConfigSnapshot, BlockRecord])
        record = session.added[-1]
        self.assertEqual(record.result, "success")
        self.assertFalse(record.released)
        self.assertEqual(record.snapshot_id, session.added[0].id)
        self.assertEqual(out["results"][0]["block_record_id"], record.id)

    def test_existing_unreleased_record_is_updated_not_duplicated(self):
        """同一端口只留一条未释放成功记录：**合并，不是再插一条**。"""
        existing = BlockRecord(id=9, switch_id=3172, port_ifindex=13, result="success",
                               released=False, snapshot_id=4, created_at=NOW)
        session = FakeSession(existing=existing)
        ch = FakeChannel([CFG_BEFORE, CFG_AFTER_SHUTDOWN])
        out = run_enforce([decision()], channel_for=lambda _sid: ch, context=context(session=session))
        self.assertEqual([type(row) for row in session.added], [PortConfigSnapshot])
        self.assertEqual(existing.snapshot_id, session.added[0].id)
        self.assertEqual(out["results"][0]["block_record_id"], 9)
        self.assertEqual(out["results"][0]["result"], "success")

    def test_channel_failure_leaves_a_failed_row_and_does_not_raise(self):
        session = FakeSession()

        def boom(_switch_id):
            raise RuntimeError("SSH 凭证缺失")

        out = run_enforce([decision()], channel_for=boom, context=context(session=session))
        self.assertEqual(out["failed"], 1)
        self.assertEqual(out["results"][0]["reason"], "channel_failed")
        self.assertEqual(len(session.added), 1)
        row = session.added[0]
        self.assertEqual(row.result, "failed")
        self.assertTrue(row.released)      # 失败不进「待解除」列表
        self.assertIsNone(row.snapshot_id)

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

    def test_already_blocked_produces_no_event(self):
        events = outcome_events({"results": [
            {"result": "failed", "reason": "already_blocked", "detail": "",
             "mac": MAC, "switch_id": 1, "port_ifindex": 7, "port_name": PORT}]})
        self.assertEqual([item["event_type"] for item in events], ["enforce_failed"])

    def test_degraded_event_says_why_it_degraded(self):
        """**降级必须留痕**：§5.2 第 6 条要求 `detail` 写明
        `requested=… executed=… reason=…`。

        只写 `action=shutdown` 的话，事后只看告警行分不出
        「按策略就该 shutdown」和「本来要隔离、预检没过才降级」。
        """
        events = outcome_events({"results": [
            {"result": "degraded", "reason": "precheck_expired",
             "detail": "requested=isolate_vlan executed=shutdown | 降级原因=precheck_expired",
             "action_taken": "shutdown", "requested_action": "isolate_vlan",
             "snapshot_id": 7, "block_record_id": 9,
             "mac": MAC, "switch_id": 1, "port_ifindex": 7, "port_name": PORT}]})
        self.assertEqual(len(events), 1)
        detail = events[0]["detail"]
        self.assertIn("requested=isolate_vlan", detail)
        self.assertIn("reason=precheck_expired", detail)
        self.assertIn("action=shutdown", detail)
        # 结构化的两列也在，事后可以按列筛
        self.assertEqual(events[0]["requested_action"], "isolate_vlan")
        self.assertEqual(events[0]["action_taken"], "shutdown")


class PayloadTests(unittest.TestCase):
    def test_round_trip_keeps_the_fields_the_executor_needs(self):
        payload = decision_payload(decision(), isolate_vlan_id=177, firmware=FW_26)
        restored = decision_from_payload(payload)
        self.assertEqual(restored.mac, MAC)
        self.assertEqual(restored.switch_id, 3172)
        self.assertEqual(restored.port_ifindex, 13)
        self.assertEqual(restored.port_name, PORT)
        self.assertEqual(restored.kind, "enqueue")
        self.assertEqual(restored.requested_action, "shutdown")
        self.assertEqual(payload["isolate_vlan_id"], 177)


class IsolateCommandTests(unittest.TestCase):
    def test_isolate_apply_uses_target_vlan_from_context(self):
        """执行器拿到的隔离 VLAN 来自策略，**不来自决策对象**。"""
        session = FakeSession()
        ch = FakeChannel([CFG_BEFORE, CFG_AFTER_ISOLATE], feedback="")
        out = run_enforce([decision("isolate_vlan")], channel_for=lambda _sid: ch,
                          context=context(session=session,
                                          precheck_by_port={(3172, 13): precheck_ok(177)}))
        self.assertEqual(out["results"][0]["action_taken"], "isolate_vlan")
        self.assertIn("port default vlan 177", ch.sent)
        row = session.added[-1]
        self.assertEqual(row.original_vlan, 321)

    def test_isolate_degrades_when_the_precheck_columns_are_missing(self):
        """没有预检三列 = 从没预检过 = 没有依据，**不许当成默认通过**。"""
        session = FakeSession()
        ch = FakeChannel([CFG_BEFORE, CFG_AFTER_SHUTDOWN], feedback="")
        out = run_enforce([decision("isolate_vlan")], channel_for=lambda _sid: ch,
                          context=context(session=session))
        item = out["results"][0]
        self.assertEqual(item["action_taken"], "shutdown")
        self.assertEqual(item["reason"], "precheck_missing")


if __name__ == "__main__":
    unittest.main()
