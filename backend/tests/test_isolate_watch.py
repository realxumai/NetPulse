"""阶段 2 隔离口看护（2026-11-19 P5）：纯规则 + 计数时序 + 执行路径。

**离线夹具不连设备**：执行路径用假通道；计数只认成功落库之后的 `commit_scans`。
判据（V7 §5.2 / §5.6.3）：
- 只要有未授权 MAC 就不恢复；`mac_count>1` 或 `suspect_cascade` 一律转人工；
- 只有白名单设备 + 有效 `authorized_vlan` + `auto_restore` 才恢复；
- `escalate_after` 按**成功扫描次数**计，最小 1；
- `ENFORCE_MODE != apply` 时只写 `*_held` 事件，一条命令都不发。
"""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse import isolate_watch as iw
from netpulse.models import (
    Base, BlockPolicy, BlockRecord, DetectionEvent, IsolateWatch, Whitelist,
)
from netpulse.settlement import PortState

NOW = datetime(2026, 11, 19, 12, 0, 0)
TOKEN = "tok-1"
PORT = "GigabitEthernet0/0/9"
IFINDEX = 8
SWITCH_ID = 1
WHITE = "aa:bb:cc:dd:ee:01"
ROGUE = "aa:bb:cc:dd:ee:99"
TWO_THREE = "V200R010C00SPC600"


def _sessions() -> Session:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return Session(engine)


def _sighting(mac, ifindex=IFINDEX, switch_id=SWITCH_ID):
    return SimpleNamespace(mac=mac, switch_id=switch_id, port_ifindex=ifindex)


class EvaluateTests(unittest.TestCase):
    def test_no_mac_keeps_and_resets(self):
        out = iw.evaluate(macs=(), authorized={WHITE}, suspect=False,
                          auto_restore=True, escalate_after=3,
                          authorized_vlan=321, isolate_vlan=3500, previous_scans=2)
        self.assertEqual(out["action"], iw.ACTION_KEEP)
        self.assertEqual(out["reason"], "no_mac")
        self.assertEqual(out["scans"], 0)

    def test_unauthorized_counts_one_scan(self):
        out = iw.evaluate(macs=(ROGUE,), authorized={WHITE}, suspect=False,
                          auto_restore=True, escalate_after=3,
                          authorized_vlan=321, isolate_vlan=3500, previous_scans=1)
        self.assertEqual(out["action"], iw.ACTION_KEEP)
        self.assertEqual(out["reason"], "unauthorized_present")
        self.assertEqual(out["scans"], 2)

    def test_escalate_at_threshold(self):
        out = iw.evaluate(macs=(ROGUE,), authorized={WHITE}, suspect=False,
                          auto_restore=True, escalate_after=3,
                          authorized_vlan=321, isolate_vlan=3500, previous_scans=2)
        self.assertEqual(out["action"], iw.ACTION_ESCALATE)
        self.assertEqual(out["scans"], 3)

    def test_escalate_after_none_never_escalates(self):
        out = iw.evaluate(macs=(ROGUE,), authorized={WHITE}, suspect=False,
                          auto_restore=True, escalate_after=None,
                          authorized_vlan=321, isolate_vlan=3500, previous_scans=99)
        self.assertEqual(out["action"], iw.ACTION_KEEP)

    def test_suspect_goes_manual_never_escalates(self):
        out = iw.evaluate(macs=(ROGUE, "aa:bb:cc:dd:ee:02"), authorized={WHITE},
                          suspect=True, auto_restore=True, escalate_after=1,
                          authorized_vlan=321, isolate_vlan=3500, previous_scans=9)
        self.assertEqual(out["action"], iw.ACTION_MANUAL_WAIT)
        self.assertEqual(out["reason"], "suspect_multi_mac")

    def test_whitelist_only_restores_when_enabled(self):
        out = iw.evaluate(macs=(WHITE,), authorized={WHITE}, suspect=False,
                          auto_restore=True, escalate_after=3,
                          authorized_vlan=321, isolate_vlan=3500, previous_scans=2)
        self.assertEqual(out["action"], iw.ACTION_RESTORE)
        self.assertEqual(out["authorized_vlan"], 321)

    def test_whitelist_only_keeps_when_switch_off(self):
        out = iw.evaluate(macs=(WHITE,), authorized={WHITE}, suspect=False,
                          auto_restore=False, escalate_after=3,
                          authorized_vlan=321, isolate_vlan=3500, previous_scans=0)
        self.assertEqual(out["action"], iw.ACTION_KEEP)
        self.assertEqual(out["reason"], "auto_restore_off")

    def test_flapping_whitelist_mac_is_not_restored(self):
        out = iw.evaluate(macs=(WHITE,), authorized={WHITE}, suspect=False,
                          auto_restore=True, escalate_after=3,
                          authorized_vlan=321, isolate_vlan=3500,
                          previous_scans=0, flapped={WHITE})
        self.assertEqual(out["action"], iw.ACTION_KEEP)
        self.assertEqual(out["reason"], "mac_flap")

    def test_invalid_or_isolate_target_keeps(self):
        for vlan in (None, 0, 4095, 3500):
            out = iw.evaluate(macs=(WHITE,), authorized={WHITE}, suspect=False,
                              auto_restore=True, escalate_after=3,
                              authorized_vlan=vlan, isolate_vlan=3500,
                              previous_scans=0)
            self.assertEqual(out["action"], iw.ACTION_KEEP, vlan)
            self.assertEqual(out["reason"], "authorized_vlan_invalid", vlan)


class CollectDecisionsTests(unittest.TestCase):
    def setUp(self):
        self.session = _sessions()
        self.session.add(Whitelist(mac_address=WHITE, authorized_vlan=321))
        self.policy = BlockPolicy(name="p", action="isolate_vlan",
                                  isolate_vlan_id=3500, auto_restore=True,
                                  escalate_after=3, enabled=True)
        self.session.add(self.policy)
        self.session.flush()
        self.record = BlockRecord(
            policy_id=self.policy.id, mac_address=ROGUE, switch_id=SWITCH_ID,
            port_ifindex=IFINDEX, port_name=PORT, action_taken="isolate_vlan",
            isolate_vlan_id=3500, result="success", released=False, created_at=NOW)
        self.session.add(self.record)
        self.session.flush()
        self.switch = SimpleNamespace(id=SWITCH_ID, firmware_version=TWO_THREE)
        self.blocks = {(SWITCH_ID, IFINDEX): self.record}

    def _run(self, macs, token=TOKEN, ifindex=IFINDEX, flapped=(), ports=None):
        if ports is None:
            ports = {(SWITCH_ID, ifindex): PortState(
                switch_id=SWITCH_ID, port_ifindex=ifindex, role="user",
                port_name=f"GigabitEthernet0/0/{ifindex}", link_type="access")}
        return iw.collect_decisions(
            self.session, self.switch,
            sightings=[_sighting(mac, ifindex=ifindex) for mac in macs],
            authorized={WHITE}, open_blocks=self.blocks, ports=ports,
            token=token, now=NOW, flapped=flapped)

    def test_counts_are_not_advanced_before_commit(self):
        decisions, _held = self._run([ROGUE])
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0].scans, 1)
        watch = self.session.query(IsolateWatch).one()
        self.assertEqual(watch.consecutive_scans, 0)
        self.assertIsNone(watch.last_scan_token)

    def test_commit_scans_then_same_token_does_not_recount(self):
        decisions, _held = self._run([ROGUE])
        iw.commit_scans(decisions, token=TOKEN, now=NOW)
        watch = self.session.query(IsolateWatch).one()
        self.assertEqual(watch.consecutive_scans, 1)
        self.assertEqual(watch.last_scan_token, TOKEN)

        again, held = self._run([ROGUE])
        self.assertEqual(again, [])
        self.assertEqual(held, set())

    def test_escalate_after_three_successful_sessions(self):
        token = TOKEN
        actions = []
        for index in range(3):
            decisions, _held = self._run([ROGUE], token=f"t{index}")
            iw.commit_scans(decisions, token=f"t{index}", now=NOW)
            actions.append(decisions[0].action)
        self.assertEqual(actions, [iw.ACTION_KEEP, iw.ACTION_KEEP,
                                   iw.ACTION_ESCALATE])

    def test_whitelist_only_restores_and_holds_port(self):
        decisions, held = self._run([WHITE])
        self.assertEqual(decisions[0].action, iw.ACTION_RESTORE)
        self.assertEqual(decisions[0].authorized_vlan, 321)
        self.assertEqual(held, {(SWITCH_ID, IFINDEX)})

    def test_unauthorized_keeps_port_available(self):
        decisions, held = self._run([ROGUE])
        self.assertFalse(decisions[0].holds_port)
        self.assertEqual(held, set())

    def test_no_mac_resets_scan_count(self):
        decisions, _ = self._run([ROGUE], token="t1")
        iw.commit_scans(decisions, token="t1", now=NOW)
        decisions, _ = self._run([], token="t2")
        self.assertEqual(decisions[0].reason, "no_mac")
        iw.commit_scans(decisions, token="t2", now=NOW)
        self.assertEqual(self.session.query(IsolateWatch).one().consecutive_scans, 0)

    def test_manual_wait_state_stays_held(self):
        self._run([ROGUE])
        watch = self.session.query(IsolateWatch).one()
        watch.state = iw.STATE_MANUAL_WAIT
        watch.hold_enforce = True
        self.session.flush()
        decisions, held = self._run([ROGUE], token="t3")
        self.assertEqual(decisions, [])
        self.assertEqual(held, {(SWITCH_ID, IFINDEX)})

    def test_multi_mac_port_goes_manual(self):
        decisions, held = self._run([ROGUE, "aa:bb:cc:dd:ee:02"])
        self.assertEqual(decisions[0].action, iw.ACTION_MANUAL_WAIT)
        self.assertEqual(held, {(SWITCH_ID, IFINDEX)})

    def test_watch_row_rebinds_when_new_record_on_same_port(self):
        """同口旧的隔离记录释放后又来新记录：看护行按端口复用，不能撞唯一约束。"""
        old = BlockRecord(switch_id=SWITCH_ID, port_ifindex=IFINDEX,
                          action_taken="isolate_vlan", result="success",
                          released=True, created_at=NOW)
        self.session.add(old)
        self.session.flush()
        stale = IsolateWatch(
            switch_id=SWITCH_ID, port_ifindex=IFINDEX,
            block_record_id=old.id, consecutive_scans=7,
            last_scan_token="old", state=iw.STATE_RESTORED, hold_enforce=True,
            created_at=NOW, updated_at=NOW)
        self.session.add(stale)
        self.session.flush()

        decisions, _ = self._run([ROGUE])
        self.session.flush()
        watch = self.session.query(IsolateWatch).one()
        self.assertEqual(watch.block_record_id, self.record.id)
        self.assertEqual(watch.consecutive_scans, 0)
        self.assertIsNone(watch.last_scan_token)
        self.assertEqual(watch.state, iw.STATE_ISOLATED)
        self.assertFalse(watch.hold_enforce)
        self.assertEqual(decisions[0].scans, 1)

    def test_non_user_or_trunk_port_goes_manual(self):
        self.policy.escalate_after = 1
        self.session.flush()
        for role, link_type, allowed, reason in (
                ("uplink", "access", None, "skipped_protected"),
                ("user", "trunk", "100 200", "skipped_not_access")):
            with self.subTest(role=role, link_type=link_type):
                ports = {(SWITCH_ID, IFINDEX): PortState(
                    switch_id=SWITCH_ID, port_ifindex=IFINDEX, role=role,
                    port_name=PORT, link_type=link_type, allowed_vlans=allowed)}
                decisions, held = self._run([ROGUE], token=f"t-{role}-{link_type}",
                                            ports=ports)
                self.assertEqual(decisions[0].action, iw.ACTION_MANUAL_WAIT)
                self.assertEqual(decisions[0].reason, reason)
                self.assertEqual(held, {(SWITCH_ID, IFINDEX)})

    def test_disabled_policy_turns_off_auto_actions(self):
        self.policy.enabled = False
        self.session.flush()
        decisions, _ = self._run([WHITE])
        self.assertEqual(decisions[0].action, iw.ACTION_KEEP)
        self.assertEqual(decisions[0].reason, "auto_restore_off")

        self.policy.escalate_after = 1
        self.policy.enabled = False
        self.session.flush()
        decisions, _ = self._run([ROGUE], token="t2")
        self.assertEqual(decisions[0].action, iw.ACTION_KEEP)
        self.assertEqual(decisions[0].reason, "unauthorized_present")

    def test_flapping_mac_does_not_escalate(self):
        self.policy.escalate_after = 1
        self.session.flush()
        decisions, _ = self._run([ROGUE], flapped={ROGUE})
        self.assertEqual(decisions[0].action, iw.ACTION_KEEP)
        self.assertEqual(decisions[0].reason, "mac_flap")
        self.assertEqual(decisions[0].scans, 1, "抖动轮照常计数，只是不动作")

    def test_manual_wait_holds_even_after_escalation(self):
        """升级后记录的 `action_taken` 已是 shutdown，manual_wait 仍要 held。"""
        self._run([ROGUE])
        watch = self.session.query(IsolateWatch).one()
        watch.state = iw.STATE_MANUAL_WAIT
        watch.hold_enforce = True
        self.record.action_taken = "shutdown"
        self.session.flush()
        decisions, held = self._run([ROGUE], token="t2")
        self.assertEqual(decisions, [])
        self.assertEqual(held, {(SWITCH_ID, IFINDEX)})

    def test_escalation_obeys_per_switch_quota(self):
        from netpulse.enforce_plan import MAX_BLOCKS_PER_SWITCH_PER_ROUND

        self.policy.escalate_after = 1
        blocks = {}
        for offset in range(MAX_BLOCKS_PER_SWITCH_PER_ROUND + 1):
            ifindex = IFINDEX + offset
            row = BlockRecord(
                policy_id=self.policy.id, mac_address=ROGUE, switch_id=SWITCH_ID,
                port_ifindex=ifindex, port_name=f"GigabitEthernet0/0/{ifindex}",
                action_taken="isolate_vlan", isolate_vlan_id=3500,
                result="success", released=False, created_at=NOW)
            self.session.add(row)
            blocks[(SWITCH_ID, ifindex)] = row
        ports = {
            (SWITCH_ID, IFINDEX + offset): PortState(
                switch_id=SWITCH_ID, port_ifindex=IFINDEX + offset, role="user",
                port_name=f"GigabitEthernet0/0/{IFINDEX + offset}",
                link_type="access")
            for offset in range(MAX_BLOCKS_PER_SWITCH_PER_ROUND + 1)
        }
        decisions, _ = iw.collect_decisions(
            self.session, self.switch,
            sightings=[_sighting(ROGUE, ifindex=IFINDEX + offset)
                       for offset in range(MAX_BLOCKS_PER_SWITCH_PER_ROUND + 1)],
            authorized={WHITE}, open_blocks=blocks, ports=ports,
            token=TOKEN, now=NOW)
        actions = [item.action for item in sorted(decisions, key=lambda d: d.key[1])]
        self.assertEqual(actions.count(iw.ACTION_ESCALATE),
                         MAX_BLOCKS_PER_SWITCH_PER_ROUND)
        self.assertEqual(actions[-1], iw.ACTION_KEEP)
        self.assertEqual(decisions[-1].reason, "skipped_quota")


class PlanHeldPortTests(unittest.TestCase):
    def _event(self, mac=ROGUE):
        return {"event_type": "unauthorized", "mac": mac, "switch_id": SWITCH_ID,
                "port_ifindex": IFINDEX, "port_name": PORT}

    def _port(self):
        from netpulse.collect_worker import PortState

        return PortState(switch_id=SWITCH_ID, port_ifindex=IFINDEX, role="user",
                         port_name=PORT, link_type="access")

    def test_held_port_is_skipped_with_reason(self):
        from netpulse.enforce_plan import plan_round

        policy = BlockPolicy(id=1, name="p", scope_type="global",
                             scope_key="global", action="isolate_vlan",
                             isolate_vlan_id=3500, enabled=True)
        plan = plan_round(
            [self._event()], ports=[self._port()], policies=[policy],
            open_blocks={}, block_effect={}, config_names={},
            held_ports={(SWITCH_ID, IFINDEX)})
        decision = plan.for_mac(ROGUE)
        self.assertFalse(decision.enqueues)
        self.assertEqual(decision.reason, "held_by_isolate_watch")

    def test_unheld_port_still_enqueues(self):
        from netpulse.enforce_plan import plan_round

        policy = BlockPolicy(id=1, name="p", scope_type="global",
                             scope_key="global", action="isolate_vlan",
                             isolate_vlan_id=3500, enabled=True)
        plan = plan_round(
            [self._event()], ports=[self._port()], policies=[policy],
            open_blocks={}, block_effect={}, config_names={}, held_ports=set())
        self.assertTrue(plan.for_mac(ROGUE).enqueues)


class FakeChannel:
    """只实现 `_restore` / `execute` 用到的那几个方法。"""

    def __init__(self, *, before, after=None, vlan_text=None, ip_text="",
                 oper_line="GigabitEthernet0/0/9  up  up  ", echo=""):
        self.before = before
        self.after = after or before
        self._vlan_text = vlan_text if vlan_text is not None else (
            f"{3500}  common  UT:U\n")
        self.ip_text = ip_text
        self.oper_line = oper_line
        self.echo = echo
        self.port_reads = 0
        self.sent = []

    def read_vlan(self, vlan_id):
        return self._vlan_text

    def read_ip_interface_brief(self):
        return self.ip_text

    def read_port_config(self, port_name):
        self.port_reads += 1
        return self.before if self.port_reads == 1 else self.after

    def send_config(self, port_name, command):
        self.sent.append(command)
        return self.echo

    def read_port_oper_line(self, port_name):
        return self.oper_line


class ExecuteTests(unittest.TestCase):
    ACCESS_ISOLATED = ("#\ninterface GigabitEthernet0/0/9\n"
                       " port link-type access\n port default vlan 3500\n#\nreturn\n")
    ACCESS_RESTORED = ("#\ninterface GigabitEthernet0/0/9\n"
                       " port link-type access\n port default vlan 321\n#\nreturn\n")

    def setUp(self):
        self.session = _sessions()
        self.session.add(Whitelist(mac_address=WHITE, authorized_vlan=321))
        self.policy = BlockPolicy(name="p", action="isolate_vlan",
                                  isolate_vlan_id=3500, auto_restore=True,
                                  escalate_after=3, enabled=True)
        self.session.add(self.policy)
        self.session.flush()
        self.record = BlockRecord(
            policy_id=self.policy.id, mac_address=ROGUE, switch_id=SWITCH_ID,
            port_ifindex=IFINDEX, port_name=PORT, action_taken="isolate_vlan",
            isolate_vlan_id=3500, original_vlan=321,
            cmd_sent=f"interface {PORT}\nport default vlan 3500",
            result="success", released=False, created_at=NOW)
        self.session.add(self.record)
        self.session.flush()
        self.switch = SimpleNamespace(id=SWITCH_ID, firmware_version=TWO_THREE)

    def _decisions(self, macs=(WHITE,), token="t1"):
        ports = {(SWITCH_ID, IFINDEX): PortState(
            switch_id=SWITCH_ID, port_ifindex=IFINDEX, role="user",
            port_name=PORT, link_type="access")}
        decisions, _ = iw.collect_decisions(
            self.session, self.switch,
            sightings=[_sighting(mac) for mac in macs],
            authorized={WHITE}, open_blocks={(SWITCH_ID, IFINDEX): self.record},
            ports=ports, token=token, now=NOW)
        return decisions

    def test_off_mode_sends_nothing_and_writes_held_event(self):
        decisions = self._decisions()
        self.assertEqual(decisions[0].action, iw.ACTION_RESTORE)
        calls = []

        def factory(_sid):
            calls.append(_sid)
            return FakeChannel(before=self.ACCESS_ISOLATED)

        out = iw.execute_decisions(
            self.session, self.switch, decisions, keys=None, now=NOW,
            mode="off", channel_factory=factory)
        self.assertEqual(calls, [])
        self.assertEqual(out["held"], 1)
        self.assertFalse(self.record.released)
        events = self.session.query(DetectionEvent).all()
        self.assertIn("isolate_restore_held", [e.event_type for e in events])

    def test_apply_restore_success(self):
        decisions = self._decisions()
        channel = FakeChannel(before=self.ACCESS_ISOLATED,
                              after=self.ACCESS_RESTORED)
        out = iw.execute_decisions(
            self.session, self.switch, decisions, keys=None, now=NOW,
            mode="apply", channel_factory=lambda _sid: channel)
        self.assertEqual(out["sent"], 1)
        self.assertEqual(channel.sent, ["port default vlan 321"])
        self.assertTrue(self.record.released)
        self.assertEqual(self.record.released_by, "system:isolate_restore")
        watch = self.session.query(IsolateWatch).one()
        self.assertEqual(watch.state, iw.STATE_RESTORED)
        self.assertTrue(watch.hold_enforce)
        events = [e.event_type for e in self.session.query(DetectionEvent).all()]
        self.assertIn("isolate_restore", events)

    def test_business_vlan_with_gateway_and_trunk_is_restorable(self):
        """业务 VLAN 有 SVI、被上游 trunk 承载都是常态——恢复不能套隔离预检那两条。"""
        decisions = self._decisions()
        channel = FakeChannel(
            before=self.ACCESS_ISOLATED, after=self.ACCESS_RESTORED,
            vlan_text="321  common  UT:U  TG:T\n",
            ip_text="Vlanif321  192.0.2.1/24  up  up\n")
        out = iw.execute_decisions(
            self.session, self.switch, decisions, keys=None, now=NOW,
            mode="apply", channel_factory=lambda _sid: channel)
        self.assertEqual(out["sent"], 1, out)
        self.assertTrue(self.record.released)

    def test_restore_blocked_when_vlan_absent(self):
        decisions = self._decisions()
        channel = FakeChannel(
            before=self.ACCESS_ISOLATED,
            vlan_text="Error: The VLAN does not exist.\n")
        out = iw.execute_decisions(
            self.session, self.switch, decisions, keys=None, now=NOW,
            mode="apply", channel_factory=lambda _sid: channel)
        self.assertEqual(out["sent"], 0)
        self.assertEqual(out["results"][0]["result"], "kept")
        self.assertEqual(out["results"][0]["reason"], "vlan_absent")
        self.assertFalse(self.record.released)
        self.assertEqual(channel.sent, [])

    def test_restore_readback_mismatch_fails_without_release(self):
        decisions = self._decisions()
        channel = FakeChannel(before=self.ACCESS_ISOLATED,
                              after=self.ACCESS_ISOLATED)
        out = iw.execute_decisions(
            self.session, self.switch, decisions, keys=None, now=NOW,
            mode="apply", channel_factory=lambda _sid: channel)
        self.assertEqual(out["results"][0]["result"], "failed")
        self.assertEqual(out["results"][0]["reason"], "readback_mismatch")
        self.assertFalse(self.record.released)

    def test_escalate_firmware_not_tested_goes_manual(self):
        self.policy.escalate_after = 1
        self.session.flush()
        decisions = self._decisions(macs=(ROGUE,))
        self.assertEqual(decisions[0].action, iw.ACTION_ESCALATE)
        self.switch.firmware_version = "V200R001C00SPC000"
        out = iw.execute_decisions(
            self.session, self.switch, decisions, keys=None, now=NOW,
            mode="apply", channel_factory=lambda _sid: self.fail("不该连设备"))
        self.assertEqual(out["results"][0]["result"], "held")
        self.assertEqual(out["results"][0]["reason"], "firmware_not_tested")
        watch = self.session.query(IsolateWatch).one()
        self.assertEqual(watch.state, iw.STATE_MANUAL_WAIT)

    def test_escalate_apply_shutdown_succeeds(self):
        from netpulse.checks import SHUTDOWN_TESTED_FIRMWARES

        firmware = sorted(SHUTDOWN_TESTED_FIRMWARES)[0]
        self.switch.firmware_version = firmware
        self.policy.escalate_after = 1
        # 隔离前的快照：升级后必须仍指向它（解除要按原配置比对）。
        self.record.snapshot_id = 777
        self.session.flush()
        decisions = self._decisions(macs=(ROGUE,))
        self.assertEqual(decisions[0].action, iw.ACTION_ESCALATE)
        shutdown_text = self.ACCESS_ISOLATED.replace(
            " port link-type access\n", " port link-type access\n shutdown\n")
        channel = FakeChannel(before=self.ACCESS_ISOLATED, after=shutdown_text)
        out = iw.execute_decisions(
            self.session, self.switch, decisions, keys=None, now=NOW,
            mode="apply", channel_factory=lambda _sid: channel)
        self.assertEqual(out["sent"], 1)
        self.assertEqual(channel.sent, ["shutdown"])
        self.assertEqual(self.record.action_taken, "shutdown")
        self.assertFalse(self.record.released)
        # 升级后仍要能查到先隔离再关断（V7 §5.6 第 3 条）
        self.assertIn("port default vlan 3500", self.record.cmd_sent or "")
        self.assertEqual(self.record.isolate_vlan_id, 3500)
        self.assertEqual(self.record.snapshot_id, 777,
                         "升级不许把快照换成隔离态，否则解除永远比对不上")
        watch = self.session.query(IsolateWatch).one()
        self.assertEqual(watch.state, iw.STATE_MANUAL_WAIT)
        events = [e.event_type for e in self.session.query(DetectionEvent).all()]
        self.assertIn("isolate_escalate_shutdown", events)

    def test_host_lock_busy_never_touches_the_device(self):
        """拿不到 per-host 锁：记 skipped，**一条命令都不发**（§2.4 写侧不降级）。"""
        class BusyLock:
            def try_acquire_for_write(self, _sid):
                return False

        decisions = self._decisions()
        calls = []
        out = iw.execute_decisions(
            self.session, self.switch, decisions, keys=None, now=NOW,
            mode="apply", lock=BusyLock(),
            channel_factory=lambda sid: calls.append(sid))
        self.assertEqual(calls, [])
        self.assertEqual(len(out["results"]), 1, out)
        self.assertEqual(out["results"][0]["result"], "skipped")
        self.assertEqual(out["results"][0]["reason"], "host_lock_busy")
        self.assertFalse(self.record.released)

    def test_restore_keeps_scan_token_untouched(self):
        decisions = self._decisions()
        iw.commit_scans(decisions, token="t1", now=NOW)
        watch = self.session.query(IsolateWatch).one()
        self.assertEqual(watch.last_scan_token, "t1")
        self.assertEqual(watch.consecutive_scans, 0)


class AssembleIsolateWiringTests(unittest.TestCase):
    """P5 的求值必须在结算之后，且 held 端口要进 `plan_round`。"""

    def _switch(self):
        return SimpleNamespace(
            id=7, mac_source="snmp", firmware_version="V200R021C00SPC100",
            ip_address="198.51.100.7", snmp_version="v2c")

    def test_isolate_fn_gets_settled_sightings_and_holds_port(self):
        from netpulse.collect_store import PortView
        from netpulse.collect_worker import CollectRuntime, assemble_round
        from netpulse.models import BlockPolicy
        from netpulse.settlement import Sighting

        mac = "00:16:31:d9:64:ee"
        ports = [PortView(7, 6, "GE0/0/6", "user")]
        seen = {}

        def fetch(_switch):
            return [Sighting(7, 6, "GE0/0/6", "user", mac)]

        def isolate_fn(outcome, keyed):
            seen["macs"] = [item.mac for item in outcome.sightings]
            seen["ports"] = set(keyed)
            return [], {(7, 6)}

        policy = BlockPolicy(id=1, name="p", scope_type="global",
                             scope_key="global", action="isolate_vlan",
                             isolate_vlan_id=3500, enabled=True)
        result = assemble_round(
            [self._switch()], ports=ports, ledger=[], authorized=set(),
            fetch=fetch, runtime=CollectRuntime(), now=NOW, policies=[policy],
            firmware_by_switch={7: "V200R021C00SPC100"},
            isolate_fn=isolate_fn,
        )
        self.assertEqual(seen["macs"], [mac], "回调拿到的是本轮结算后的 sighting")
        self.assertIn((7, 6), seen["ports"])
        self.assertEqual(result["held_ports"], {(7, 6)})
        self.assertEqual(result["plan"].for_mac(mac).reason,
                         "held_by_isolate_watch")

    def test_manual_wait_ports_is_read_only_and_scoped(self):
        session = _sessions()
        session.add(IsolateWatch(
            switch_id=SWITCH_ID, port_ifindex=IFINDEX, block_record_id=1,
            state=iw.STATE_MANUAL_WAIT, created_at=NOW, updated_at=NOW))
        session.add(IsolateWatch(
            switch_id=SWITCH_ID, port_ifindex=9, block_record_id=2,
            state=iw.STATE_ISOLATED, created_at=NOW, updated_at=NOW))
        session.add(IsolateWatch(
            switch_id=2, port_ifindex=IFINDEX, block_record_id=3,
            state=iw.STATE_MANUAL_WAIT, created_at=NOW, updated_at=NOW))
        session.flush()
        self.assertEqual(iw.manual_wait_ports(session, SWITCH_ID),
                         {(SWITCH_ID, IFINDEX)})


class ResetWatchTests(unittest.TestCase):
    def setUp(self):
        self.session = _sessions()
        self.record = BlockRecord(
            switch_id=SWITCH_ID, port_ifindex=IFINDEX, port_name=PORT,
            action_taken="isolate_vlan", isolate_vlan_id=3500,
            result="success", released=False, created_at=NOW)
        self.session.add(self.record)
        self.session.flush()
        self.watch = IsolateWatch(
            switch_id=SWITCH_ID, port_ifindex=IFINDEX,
            block_record_id=self.record.id, consecutive_scans=3,
            last_scan_token="t3", state=iw.STATE_MANUAL_WAIT,
            hold_enforce=True, created_at=NOW, updated_at=NOW)
        self.session.add(self.watch)
        self.session.flush()

    def test_reset_clears_manual_wait(self):
        out = iw.reset_manual_wait(self.session, self.record.id,
                                   operator="u", now=NOW)
        self.assertEqual(out["state"], iw.STATE_ISOLATED)
        self.assertEqual(self.watch.consecutive_scans, 0)
        self.assertFalse(self.watch.hold_enforce)
        self.assertIsNone(self.watch.last_scan_token)

    def test_reset_rejects_port_that_escalated_to_shutdown(self):
        from netpulse.errors import ApiError

        self.record.action_taken = "shutdown"
        self.session.flush()
        with self.assertRaises(ApiError) as ctx:
            iw.reset_manual_wait(self.session, self.record.id, operator="u", now=NOW)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.message, "port_shutdown_manual")

    def test_reset_rejects_non_manual_wait(self):
        from netpulse.errors import ApiError

        self.watch.state = iw.STATE_ISOLATED
        self.session.flush()
        with self.assertRaises(ApiError) as ctx:
            iw.reset_manual_wait(self.session, self.record.id, operator="u", now=NOW)
        self.assertEqual(ctx.exception.message, "not_manual_wait")


class BlockRecordWatchViewTests(unittest.TestCase):
    def test_watch_block_includes_mac_count_and_state(self):
        from netpulse.block_records import list_block_records
        from netpulse.models import SwitchPort

        session = _sessions()
        record = BlockRecord(
            switch_id=SWITCH_ID, port_ifindex=IFINDEX, port_name=PORT,
            action_taken="isolate_vlan", isolate_vlan_id=3500,
            result="success", released=False, created_at=NOW)
        session.add(record)
        session.flush()
        session.add(SwitchPort(switch_id=SWITCH_ID, port_ifindex=IFINDEX,
                               port_name=PORT, mac_count=2))
        session.add(IsolateWatch(
            switch_id=SWITCH_ID, port_ifindex=IFINDEX, block_record_id=record.id,
            consecutive_scans=2, state=iw.STATE_ISOLATED,
            created_at=NOW, updated_at=NOW))
        session.flush()
        rows = list_block_records(session)
        self.assertEqual(len(rows), 1)
        watch = rows[0]["watch"]
        self.assertEqual(watch["state"], iw.STATE_ISOLATED)
        self.assertEqual(watch["consecutive_scans"], 2)
        self.assertEqual(watch["mac_count"], 2)
        self.assertIn("保持隔离", watch["next_step"])

    def test_disabled_policy_does_not_advertise_auto_actions(self):
        from netpulse.block_records import list_block_records

        session = _sessions()
        policy = BlockPolicy(name="p", action="isolate_vlan", isolate_vlan_id=3500,
                             auto_restore=True, escalate_after=3, enabled=False)
        session.add(policy)
        session.flush()
        record = BlockRecord(
            policy_id=policy.id, switch_id=SWITCH_ID, port_ifindex=IFINDEX,
            port_name=PORT, action_taken="isolate_vlan", isolate_vlan_id=3500,
            result="success", released=False, created_at=NOW)
        session.add(record)
        session.flush()
        session.add(IsolateWatch(
            switch_id=SWITCH_ID, port_ifindex=IFINDEX, block_record_id=record.id,
            consecutive_scans=2, state=iw.STATE_ISOLATED,
            created_at=NOW, updated_at=NOW))
        session.flush()
        watch = list_block_records(session)[0]["watch"]
        self.assertFalse(watch["auto_restore"])
        self.assertIsNone(watch["escalate_after"])
        self.assertIn("未启用", watch["next_step"])


class PolicyStage2Tests(unittest.TestCase):
    def setUp(self):
        from netpulse.policies import create_policy

        self.create_policy = create_policy
        self.session = _sessions()

    def _create(self, **body):
        return self.create_policy(self.session, operator="u", body=body, now=NOW)

    def test_isolate_policy_accepts_stage2_fields(self):
        view = self._create(name="p", action="isolate_vlan", isolate_vlan_id=3500,
                            auto_restore=True, escalate_after=3)
        self.assertTrue(view["auto_restore"])
        self.assertEqual(view["escalate_after"], 3)
        self.assertEqual(view["isolate_vlan_id"], 3500)

    def test_stage2_defaults_off(self):
        view = self._create(name="p", action="isolate_vlan")
        self.assertFalse(view["auto_restore"])
        self.assertIsNone(view["escalate_after"])

    def test_non_isolate_policy_rejects_stage2(self):
        from netpulse.errors import ApiError

        with self.assertRaises(ApiError) as ctx:
            self._create(name="p", action="alert", auto_restore=True)
        self.assertEqual(ctx.exception.message, "auto_restore")
        with self.assertRaises(ApiError) as ctx:
            self._create(name="p", action="shutdown", escalate_after=3)
        self.assertEqual(ctx.exception.message, "escalate_after")

    def test_stage2_types_are_strict(self):
        from netpulse.errors import ApiError

        for body, field in (
                ({"auto_restore": "false"}, "auto_restore"),
                ({"escalate_after": True}, "escalate_after")):
            with self.subTest(body=body), self.assertRaises(ApiError) as ctx:
                self._create(name="p", action="isolate_vlan", **body)
            self.assertEqual(ctx.exception.message, field)

    def test_escalate_after_must_be_positive(self):
        from netpulse.errors import ApiError

        with self.assertRaises(ApiError) as ctx:
            self._create(name="p", action="isolate_vlan", escalate_after=0)
        self.assertEqual(ctx.exception.message, "escalate_after")

    def test_switching_to_alert_clears_stage2(self):
        from netpulse.policies import update_policy

        view = self._create(name="p", action="isolate_vlan", auto_restore=True,
                            escalate_after=3)
        updated = update_policy(self.session, view["id"], operator="u",
                                body={"action": "alert"}, now=NOW)
        self.assertFalse(updated["auto_restore"])
        self.assertIsNone(updated["escalate_after"])

    def test_update_rejects_stage2_on_non_isolate(self):
        from netpulse.errors import ApiError
        from netpulse.policies import update_policy

        view = self._create(name="p", action="alert")
        with self.assertRaises(ApiError) as ctx:
            update_policy(self.session, view["id"], operator="u",
                          body={"escalate_after": 3}, now=NOW)
        self.assertEqual(ctx.exception.message, "escalate_after")


if __name__ == "__main__":
    unittest.main()
