"""trap-target dry-run 的票据、逐台结果与审计（sqlite，不连设备）。

**不测 SSH 读取本身**：`read_device()` 的真机路径由 B4 的 `.27` 实测验收；
这里用注入的 `reader` 钉住「读回之后怎么判、怎么写票据、怎么写审计」。
"""

import json
import os
import unittest
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session

from netpulse import config_pack as cp
from netpulse import config_push
from netpulse.errors import ApiError
from netpulse.models import ApiIdempotency, AuditLog, Base, Switch, TaskRun


CONFIG_OK = """#
sysname test
#
snmp-agent local-engineid 8000DDED033CC786DE2240
snmp-agent sys-info version v3
snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview
snmp-agent mib-view included HWview internet
snmp-agent usm-user v3 u1
snmp-agent usm-user v3 u1 group nms01
#
return
interface GigabitEthernet0/0/1
 port link-type access
return
"""

TRAP_ALL_OK = """Feature name: RUMNG
Trap name                       Default switch status   Current switch status
FMRuMngRuPortLinkDown           on                      on
FMRuMngRuPortLinkUp             on                      on

Feature name: IFNET
Trap name                       Default switch status   Current switch status
linkDown                        off                     on
linkUp                          off                     on
"""

TARGET_LINE = ("snmp-agent target-host trap address udp-domain 192.127.32.11 "
               "params securityname u1 v3 privacy")


def _facts(**overrides):
    base = dict(
        switch_id=3172,
        name="test",
        ip_address="192.127.241.27",
        vendor="huawei",
        firmware="V200R024C00SPC500",
        engine_id_db="8000DDED033CC786DE2240",
        config_text=CONFIG_OK,
        trap_all_text=TRAP_ALL_OK,
        live_engine_id="SNMP local EngineID: 8000DDED033CC786DE2240",
    )
    base.update(overrides)
    return cp.DeviceFacts(**base)


class ConfigPushDryRunTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.now = datetime(2026, 11, 6, 12, 0, 0)
        with Session(self.engine) as session:
            session.add(Switch(
                id=3172,
                name="test",
                ip_address="192.127.241.27",
                vendor="huawei",
                firmware_version="V200R024C00SPC500",
                snmp_engine_id="8000DDED033CC786DE2240",
                is_active=True,
            ))
            session.commit()
        self.env = patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.engine.dispose()

    def dry_run(self, **overrides):
        kwargs = dict(
            engine=self.engine,
            client_id=7,
            client_name="ops-client",
            ticket_id="T-20261106-1",
            switch_ids=[3172],
            address="192.127.32.11",
            user="u1",
            keys=None,
            now=self.now,
            ip_source="192.127.32.11",
            reader=lambda switch: _facts(),
        )
        kwargs.update(overrides)
        return config_push.dry_run(**kwargs)

    def test_flag_off_is_refused_before_connecting(self):
        with patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "0"}):
            with self.assertRaises(ApiError) as ctx:
                self.dry_run()
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.message, "config_push_disabled")

    def test_old_vrp_ticket_carries_the_short_undo(self):
        """§30.28：`V100R006C05` 的票据撤销参考必须是短形态，不是 R024 长形态。

        借用 `_facts()` 的就绪配置、只换固件串——测的是撤销骨架分派，
        不是老 VRP 的配置方言（那由字典与 11-10 真机留档负责）。
        """
        plan = self.dry_run(
            ticket_id="T-20261111-oldvrp",
            reader=lambda switch: _facts(firmware="V100R006C05"))
        self.assertEqual(plan["summary"], {"planned": 1, "noop": 0, "refused": 0})
        self.assertEqual(plan["items"][0]["undo_commands"], [
            "undo snmp-agent target-host 192.127.32.11 securityname u1"])

    def test_planned_writes_ticket_and_audit(self):
        called = []

        def reader(switch):
            called.append(switch.id)
            return _facts()

        plan = self.dry_run(reader=reader)
        self.assertEqual(called, [3172])
        self.assertEqual(plan["summary"], {"planned": 1, "noop": 0, "refused": 0})
        item = plan["items"][0]
        self.assertEqual(item["state"], "planned")
        self.assertEqual(item["commands"], [
            "snmp-agent target-host trap address udp-domain 192.127.32.11 "
            "params securityname u1 v3 privacy"])
        self.assertEqual(item["undo_commands"], [
            "undo snmp-agent target-host trap address udp-domain 192.127.32.11 "
            "params securityname u1"])
        self.assertEqual(plan["pack"], "trap-target")
        self.assertEqual(plan["form"], "trap")

        with Session(self.engine) as session:
            row = session.scalars(select(ApiIdempotency)).one()
            self.assertEqual(row.op_state, "planned")
            self.assertEqual(row.request_fingerprint, plan["dry_run_digest"])
            stored = json.loads(row.response_body)
            self.assertEqual(stored["items"][0]["state"], "planned")
            audit = session.scalars(select(AuditLog)).one()
            self.assertEqual(audit.action, "trap_target_dry_run")
            self.assertEqual(audit.username, "ops-client")
            self.assertEqual(json.loads(audit.detail)["summary"]["planned"], 1)

    def test_noop_when_target_already_present(self):
        plan = self.dry_run(reader=lambda switch: _facts(config_text=CONFIG_OK + TARGET_LINE + "\n"))
        self.assertEqual(plan["items"][0]["state"], "noop")
        self.assertEqual(plan["items"][0]["reason"], "target_present")
        self.assertNotIn("commands", plan["items"][0])

    def test_refused_missing_notify_view_carries_no_commands(self):
        broken = CONFIG_OK.replace(
            "snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview",
            "snmp-agent group v3 nms01 privacy read-view HWview")
        plan = self.dry_run(reader=lambda switch: _facts(config_text=broken))
        item = plan["items"][0]
        self.assertEqual(item["state"], "refused")
        self.assertEqual(item["reason"], "missing_notify_view")
        self.assertIn("notify-view", item["reason_text"])
        self.assertNotIn("commands", item)

    def test_refused_engine_mismatch(self):
        plan = self.dry_run(reader=lambda switch: _facts(
            engine_id_db="8000DDED033CC786D87450"))
        self.assertEqual(plan["items"][0]["reason"], "engine_id_mismatch")

    def test_read_error_is_a_per_switch_refusal(self):
        def reader(switch):
            raise config_push.DeviceReadError(cp.SYSNAME_MISMATCH, {"prompt": "other"})

        plan = self.dry_run(reader=reader)
        self.assertEqual(plan["items"][0]["state"], "refused")
        self.assertEqual(plan["items"][0]["reason"], "sysname_mismatch")

    def test_unknown_switch_is_refused(self):
        with Session(self.engine) as session:
            session.query(Switch).delete()
            session.commit()
        plan = self.dry_run()
        self.assertEqual(plan["items"][0]["reason"], "switch_not_found")

    def test_same_ticket_is_idempotent_and_does_not_reconnect(self):
        calls = []

        def reader(switch):
            calls.append(switch.id)
            return _facts()

        first = self.dry_run(reader=reader)
        second = self.dry_run(reader=reader)
        self.assertEqual(calls, [3172])
        self.assertEqual(first, second)

    def test_same_ticket_different_target_is_fingerprint_conflict(self):
        self.dry_run()
        with self.assertRaises(ApiError) as ctx:
            self.dry_run(address="192.127.32.12")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.message, "fingerprint")

    def test_too_many_switches_is_rejected(self):
        with self.assertRaises(ApiError) as ctx:
            self.dry_run(ticket_id="T-2", switch_ids=[3172, 3173])
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.message, "too_many_switches")

    def test_invalid_target_is_rejected_before_connecting(self):
        called = []
        for address, user in (("192.127.32.11", "u1 v3 privacy"), ("not-ip", "u1")):
            with self.assertRaises(ApiError) as ctx:
                self.dry_run(ticket_id=f"T-{address}-{user}", address=address, user=user,
                             reader=lambda s: called.append(s.id) or _facts())
            self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- apply


READBACK_OK = """Target-host NO. 1
-----------------------------------------------------------
  IP-address    : 192.127.32.11
  Domain        : -
  Source interface : -
  VPN instance  : -
  Security name : u1
  Port          : 162
  Type          : trap
  Version       : v3
  Level         : Privacy
  NMS type      : NMS
  With ext-vb   : No
-----------------------------------------------------------
"""


class FakeDevice:
    def __init__(self, facts, *, echo="", readback=READBACK_OK, on_send=None):
        self.facts = facts
        self.echo = echo
        self.readback = readback
        self.on_send = on_send
        self.sent = []
        self.closed = False

    def read_facts(self):
        return self.facts

    def send_config_line(self, command, *, confirm_prompt=None):
        self.sent.append((command, confirm_prompt))
        if self.on_send is not None:
            self.on_send(self)
        return self.echo

    def read_targets(self):
        return self.readback

    def read_config(self):
        return self.facts.config_text + (TARGET_LINE + "\n" if self.sent else "")

    def close(self):
        self.closed = True


class FakeLock:
    def __init__(self, *, acquired=True, renew_failed=False):
        self.acquired = acquired
        self.renew_failed_flag = renew_failed
        self.released = []

    def try_acquire(self, switch_id):
        return self.acquired

    def renew_failed(self, switch_id):
        return self.renew_failed_flag

    def release(self, switch_id):
        self.released.append(switch_id)


class FakeRenewer:
    def __init__(self):
        self.tracked = []
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def track(self, switch_id):
        self.tracked.append(switch_id)

    def untrack(self, switch_id):
        self.tracked.remove(switch_id)


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.now = datetime(2026, 11, 6, 12, 30, 0)
        with Session(self.engine) as session:
            session.add(Switch(
                id=3172, name="test", ip_address="192.127.241.27", vendor="huawei",
                firmware_version="V200R024C00SPC500",
                snmp_engine_id="8000DDED033CC786DE2240", is_active=True))
            session.commit()
        self.env = patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"})
        self.env.start()
        self._wait = config_push.LOCK_WAIT_SEC
        config_push.LOCK_WAIT_SEC = 0

    def tearDown(self):
        config_push.LOCK_WAIT_SEC = self._wait
        self.env.stop()
        self.engine.dispose()

    def make_planned_ticket(self, *, facts=None, ticket_id="T-APPLY-1"):
        plan = config_push.dry_run(
            self.engine, client_id=7, client_name="ops-client", ticket_id=ticket_id,
            switch_ids=[3172], address="192.127.32.11", user="u1", keys=None,
            now=self.now, reader=lambda sw: facts or _facts())
        with Session(self.engine) as session:
            row = session.scalars(select(ApiIdempotency)).one()
            row.op_state = "applying"
            session.commit()
        return plan

    def run_apply(self, plan, *, device=None, lock=None, renewer=None):
        device = device or FakeDevice(_facts())
        lock = lock or FakeLock()
        renewer = renewer or FakeRenewer()
        result = config_push.apply_ticket(
            self.engine, client_id=7, ticket_id=plan["ticket_id"],
            digest=plan["dry_run_digest"], keys=None, now=self.now,
            session_factory=lambda switch: device, lock=lock,
            renewer_factory=lambda _lock: renewer)
        return result, device, lock, renewer

    def test_planned_apply_writes_then_reads_back(self):
        plan = self.make_planned_ticket()
        result, device, lock, renewer = self.run_apply(plan)

        self.assertEqual(result["op_state"], "applied")
        item = result["items"][0]
        self.assertEqual(item["state"], "applied")
        self.assertEqual(item["commands_sent"], [
            "snmp-agent target-host trap address udp-domain 192.127.32.11 "
            "params securityname u1 v3 privacy"])
        self.assertFalse(item["startup_saved"])
        self.assertIn("before_sha", item)
        self.assertIn("after_sha", item)
        self.assertTrue(device.closed)
        self.assertEqual(lock.released, [3172])
        self.assertEqual(renewer.tracked, [])
        self.assertTrue(renewer.stopped)

        with Session(self.engine) as session:
            row = session.scalars(select(ApiIdempotency)).one()
            self.assertEqual(row.op_state, "applied")
            stored = json.loads(row.response_body)
            self.assertEqual(stored["items"][0]["state"], "applied")
            audit = session.scalars(
                select(AuditLog).where(AuditLog.action == "trap_target_apply")).one()
            self.assertEqual(json.loads(audit.detail)["summary"]["applied"], 1)
            run = session.scalars(
                select(TaskRun).where(TaskRun.task_name == "trap_target_apply")).one()
            self.assertEqual(run.status, "applied")
            self.assertIn("duration_sec", json.loads(run.message))

    def test_readback_mismatch_marks_failed(self):
        # 读到了、但对不上（地址不同）⇒ 只有这一类才叫「不一致」（§30.17）
        plan = self.make_planned_ticket()
        device = FakeDevice(_facts(), readback=(
            "Target-host NO. 1\n  Ip-address : 192.127.9.9\n  Port : 162\n"
            "  Type : trap\n  Version : v3\n  Level : Privacy\n  Security name : u1\n"))
        result, _, _, _ = self.run_apply(plan, device=device)
        self.assertEqual(result["op_state"], "failed")
        self.assertEqual(result["items"][0]["reason"], "readback_mismatch")
        self.assertEqual(len(result["items"][0]["commands_sent"]), 1)

    def test_empty_readback_is_blocked_not_mismatch(self):
        # 读回为空 = **没判出结论**，不是「三项不一致」：旧实现把它写成
        # `readback_mismatch`，人就会去查根本不存在的那三项（§30.17）。
        plan = self.make_planned_ticket()
        device = FakeDevice(_facts(), readback="")
        result, _, _, _ = self.run_apply(plan, device=device)
        self.assertEqual(result["op_state"], "failed")
        item = result["items"][0]
        self.assertEqual(item["reason"], "readback_blocked")
        self.assertIn("empty_readback", item["reason_text"])

    def test_prerequisite_disappearing_after_dry_run_is_refused_without_write(self):
        broken = CONFIG_OK.replace(
            "snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview",
            "snmp-agent group v3 nms01 privacy read-view HWview")
        plan = self.make_planned_ticket()
        device = FakeDevice(_facts(config_text=broken))
        result, device, _, _ = self.run_apply(plan, device=device)
        self.assertEqual(result["items"][0]["state"], "refused")
        self.assertEqual(result["items"][0]["reason"], "missing_notify_view")
        self.assertEqual(device.sent, [])

    def test_target_added_between_dry_run_and_apply_is_noop(self):
        # dry-run 说 planned，apply 前别人补上了同一条 target：这一台没有可写的动作。
        plan = self.make_planned_ticket()
        device = FakeDevice(_facts(config_text=CONFIG_OK + TARGET_LINE + "\n"))
        result, device, _, _ = self.run_apply(plan, device=device)
        self.assertEqual(result["op_state"], "applied")
        self.assertEqual(result["items"][0]["state"], "noop")
        self.assertEqual(result["items"][0]["reason"], "target_present")
        self.assertEqual(device.sent, [])

    def test_lock_busy_is_failed_without_opening_ssh(self):
        plan = self.make_planned_ticket()
        opened = []
        result = config_push.apply_ticket(
            self.engine, client_id=7, ticket_id=plan["ticket_id"],
            digest=plan["dry_run_digest"], keys=None, now=self.now,
            session_factory=lambda switch: opened.append(switch.id) or FakeDevice(_facts()),
            lock=FakeLock(acquired=False), renewer_factory=lambda _lock: FakeRenewer())
        self.assertEqual(result["items"][0]["state"], "failed")
        self.assertEqual(result["items"][0]["reason"], "per_host_lock_busy")
        self.assertEqual(opened, [])

    def test_renew_failure_stops_before_write(self):
        plan = self.make_planned_ticket()
        device = FakeDevice(_facts())
        result, _, _, _ = self.run_apply(
            plan, device=device, lock=FakeLock(renew_failed=True))
        self.assertEqual(result["items"][0]["state"], "failed")
        self.assertEqual(result["items"][0]["reason"], "lock_renew_failed")
        self.assertEqual(device.sent, [])

    def test_cli_error_is_failed(self):
        plan = self.make_planned_ticket()
        device = FakeDevice(_facts(), echo="Error: Unrecognized command found at '^' position.")
        result, _, _, _ = self.run_apply(plan, device=device)
        self.assertEqual(result["items"][0]["state"], "failed")
        self.assertEqual(result["items"][0]["reason"], "cli_error")
        self.assertIn("unrecognized", result["items"][0]["detail"]["feedback_errors"])

    def test_second_apply_returns_existing_without_second_write(self):
        plan = self.make_planned_ticket()
        device = FakeDevice(_facts())
        first, _, _, _ = self.run_apply(plan, device=device)
        second, _, _, _ = self.run_apply(plan, device=device)
        self.assertEqual(first["op_state"], "applied")
        self.assertEqual(second["op_state"], "applied")
        self.assertEqual(len(device.sent), 1)


class ApplyRequestTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.now = datetime(2026, 11, 6, 13, 0, 0)
        with Session(self.engine) as session:
            session.add(Switch(
                id=3172, name="test", ip_address="192.127.241.27", vendor="huawei",
                firmware_version="V200R024C00SPC500",
                snmp_engine_id="8000DDED033CC786DE2240", is_active=True))
            session.commit()
        self.env = patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.engine.dispose()

    def planned(self, ticket_id="T-REQ-1", *, config_text=None):
        return config_push.dry_run(
            self.engine, client_id=7, client_name="ops-client", ticket_id=ticket_id,
            switch_ids=[3172], address="192.127.32.11", user="u1", keys=None,
            now=self.now, reader=lambda sw: _facts(config_text=config_text or CONFIG_OK))

    def test_confirm_and_digest_are_mandatory(self):
        plan = self.planned()
        with self.assertRaises(ApiError) as ctx:
            config_push.request_apply(
                self.engine, client_id=7, client_name="ops", ticket_id=plan["ticket_id"],
                digest=plan["dry_run_digest"], confirm=False, now=self.now)
        self.assertEqual(ctx.exception.message, "confirm")
        with self.assertRaises(ApiError) as ctx:
            config_push.request_apply(
                self.engine, client_id=7, client_name="ops", ticket_id=plan["ticket_id"],
                digest="0" * 64, confirm=True, now=self.now)
        self.assertEqual(ctx.exception.message, "fingerprint")

    def test_request_moves_planned_to_applying_and_enqueues(self):
        plan = self.planned()
        calls = []
        data = config_push.request_apply(
            self.engine, client_id=7, client_name="ops", ticket_id=plan["ticket_id"],
            digest=plan["dry_run_digest"], confirm=True, now=self.now,
            enqueue=lambda *args: calls.append(args))
        self.assertEqual(data["op_state"], "applying")
        self.assertEqual(calls, [(7, plan["ticket_id"], plan["dry_run_digest"], None)])
        with Session(self.engine) as session:
            row = session.scalars(select(ApiIdempotency)).one()
            self.assertEqual(row.op_state, "applying")
            self.assertEqual(row.response_status, 202)

    def test_double_request_is_in_progress(self):
        plan = self.planned()
        config_push.request_apply(
            self.engine, client_id=7, client_name="ops", ticket_id=plan["ticket_id"],
            digest=plan["dry_run_digest"], confirm=True, now=self.now,
            enqueue=lambda *args: None)
        with self.assertRaises(ApiError) as ctx:
            config_push.request_apply(
                self.engine, client_id=7, client_name="ops", ticket_id=plan["ticket_id"],
                digest=plan["dry_run_digest"], confirm=True, now=self.now,
                enqueue=lambda *args: None)
        self.assertEqual(ctx.exception.message, "in_progress")

    def test_enqueue_failure_rolls_back_to_planned(self):
        plan = self.planned()
        with self.assertRaises(ApiError) as ctx:
            config_push.request_apply(
                self.engine, client_id=7, client_name="ops", ticket_id=plan["ticket_id"],
                digest=plan["dry_run_digest"], confirm=True, now=self.now,
                enqueue=lambda *args: (_ for _ in ()).throw(RuntimeError("broker")))
        self.assertEqual(ctx.exception.status, 503)
        with Session(self.engine) as session:
            row = session.scalars(select(ApiIdempotency)).one()
            self.assertEqual(row.op_state, "planned")

    def test_nothing_to_apply_when_dry_run_was_noop(self):
        plan = self.planned(config_text=CONFIG_OK + TARGET_LINE + "\n")
        self.assertEqual(plan["items"][0]["state"], "noop")
        with self.assertRaises(ApiError) as ctx:
            config_push.request_apply(
                self.engine, client_id=7, client_name="ops", ticket_id=plan["ticket_id"],
                digest=plan["dry_run_digest"], confirm=True, now=self.now,
                enqueue=lambda *args: None)
        self.assertEqual(ctx.exception.message, "nothing_to_apply")
