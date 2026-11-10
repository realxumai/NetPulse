"""§30.18：**「本包不用发命令」不等于「trap 送得到」**。

现场事故（2026-11-10，`241.21` / S2700 / `V100R006C05`）：trap 抽屉里「只读预演」
显示无需下发、「重读设备核对」三项 blocking 全过，而人去设备上看配置，**一条
`snmp-agent target-host` 都没有**——trap 一个也到不了 192.127.32.11。

两份读数都没错：`snmp-link-trap` 的判据里确实没有 target-host（那是 pack 1 的
职责）。错的是**没人把「送达」这件事说出来**。这里钉三件事：

1. `trap_delivery_state()` 的四种状态与「不猜」原则；
2. 该警告**不改变** `planned/noop`，也不改 `all_ok`（顺序是「先 pack 2 后 pack 1」，
   把送达问题变阻断只会让人连前置都补不上）；
3. pack 1 自己就有 blocking 的 target_host 核对项 ⇒ 不重复说。
"""

import unittest
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse import config_pack as cp
from netpulse import config_push
from netpulse.models import Base, Switch

NOW = datetime(2026, 11, 10, 8, 40, 0)
RECV = "192.127.32.11"

#: `241.21` 现场原文（只留判据相关行，cipher 打码）：有 group/usm-user/IFNET
#: 12 条 trap-name，**没有一条 target-host**。
CONFIG_24121 = """#
snmp-agent
snmp-agent local-engineid 000007DB7F00000100000FA1
snmp-agent sys-info version v3
snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview
snmp-agent mib-view included HWview iso
snmp-agent usm-user v3 u2 group nms01
snmp-agent usm-user v3 u2 authentication-mode sha cipher <REDACTED>
snmp-agent usm-user v3 u2 privacy-mode des56 cipher <REDACTED>
snmp-agent trap enable feature-name IFNET trap-name linkUp
snmp-agent trap enable feature-name IFNET trap-name linkDown
#
return
"""

TRAP_ALL_ON = """--------------------------------------------------------------------------
Trap name          Default switch status   Current switch status
--------------------------------------------------------------------------
linkUp             : off                   : on
linkDown           : off                   : on
"""


def _with_target_host(ip):
    """插一条 target-host（`241.21` 缺的就是这一行）。"""
    return CONFIG_24121.replace(
        "snmp-agent sys-info version v3",
        "snmp-agent sys-info version v3\n"
        f"snmp-agent target-host trap address udp-domain {ip} "
        "params securityname u2 v3 privacy")


def _facts(config=CONFIG_24121, firmware="V100R006C05"):
    return cp.DeviceFacts(
        switch_id=319, name="241.21|4#1F_LT", ip_address="192.127.241.21",
        vendor="huawei", firmware=firmware,
        engine_id_db="000007DB7F00000100000FA1",
        config_text=config, trap_all_text=TRAP_ALL_ON,
        live_engine_id="SNMP local EngineID: 000007DB7F00000100000FA1")


class DeliveryStateTests(unittest.TestCase):
    """四种状态，逐一钉死；**读不到就说不确定，不猜通**。"""

    def test_no_target_host(self):
        state = cp.trap_delivery_state(CONFIG_24121, RECV)
        self.assertEqual(state["state"], "no_target_host")
        self.assertFalse(state["ok"])
        self.assertEqual(state["target_hosts"], [])
        self.assertEqual(state["receive_address"], RECV)

    def test_ok_when_points_to_receive_address(self):
        state = cp.trap_delivery_state(_with_target_host(RECV), RECV)
        self.assertEqual(state["state"], "ok")
        self.assertTrue(state["ok"])
        self.assertEqual(state["target_hosts"], [RECV])

    def test_points_elsewhere(self):
        state = cp.trap_delivery_state(_with_target_host("10.0.0.9"), RECV)
        self.assertEqual(state["state"], "points_elsewhere")
        self.assertFalse(state["ok"])
        self.assertEqual(state["target_hosts"], ["10.0.0.9"])

    def test_receive_unknown(self):
        """产品侧没配接收地址 ⇒ 无从比对。读数照给，但**不判为通**于界面。"""
        with patch("netpulse.app_settings.receive_address", return_value=None):
            state = cp.trap_delivery_state(_with_target_host(RECV))
        self.assertEqual(state["state"], "receive_unknown")
        self.assertIsNone(state["receive_address"])
        self.assertTrue(state["ok"])  # 不阻断，但状态本身区分得出来
        self.assertEqual(cp.delivery_warning(state), "")

    def test_warning_texts_are_actionable(self):
        no_host = cp.delivery_warning({"state": "no_target_host",
                                       "receive_address": RECV, "target_hosts": []})
        self.assertIn("target-host", no_host)
        self.assertIn(RECV, no_host)
        self.assertIn("trap-target", no_host)
        elsewhere = cp.delivery_warning({"state": "points_elsewhere",
                                         "receive_address": RECV,
                                         "target_hosts": ["10.0.0.9"]})
        self.assertIn("10.0.0.9", elsewhere)
        self.assertIn(RECV, elsewhere)
        self.assertEqual(cp.delivery_warning({"state": "ok"}), "")


class LinkPackCarriesDeliveryTests(unittest.TestCase):
    """link 包判 `noop` 时也必须把送达状态一起带出来。"""

    def test_noop_detail_has_delivery(self):
        facts = _facts()
        plan = cp.SNMP_LINK_TRAP.plan(facts, address="", user="u2",
                                      skip_firmware_gate=True)
        self.assertEqual(plan.noop_reason, cp.ALREADY_CONFIGURED)
        self.assertIn("delivery", plan.prereq.detail)
        self.assertEqual(plan.prereq.detail["delivery"]["state"], "no_target_host")


class DryRunWarningTests(unittest.TestCase):
    """dry-run 的 `warnings`：**状态还是 noop**，只是多一句实话。"""

    def setUp(self):
        import os
        self._env = patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"})
        self._env.start()
        self.addCleanup(self._env.stop)
        self._recv = patch("netpulse.app_settings.receive_address", return_value=RECV)
        self._recv.start()
        self.addCleanup(self._recv.stop)

    def _engine(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool)
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(Switch(
                id=319, name="241.21|4#1F_LT", ip_address="192.127.241.21",
                vendor="huawei", firmware_version="V100R006C05",
                snmp_engine_id="000007DB7F00000100000FA1", snmp_v3_user="u2",
                is_active=True))
            session.commit()
        return engine

    def _dry_run(self, engine, ticket_id="T-delivery-1"):
        return config_push.dry_run(
            engine, client_id=1, client_name="tester", ticket_id=ticket_id,
            switch_ids=[319], address="", user="u2", keys=None, now=NOW,
            reader=lambda switch: _facts(), pack_id="snmp-link-trap",
            risk_confirmed=True)

    def test_noop_ticket_carries_delivery_warning(self):
        plan = self._dry_run(self._engine())
        item = plan["items"][0]
        self.assertEqual(item["state"], "noop")          # 不因送达问题改成 refused/blocked
        self.assertEqual(plan["summary"]["noop"], 1)
        self.assertEqual(len(item["warnings"]), 1)
        self.assertIn("target-host", item["warnings"][0])
        self.assertEqual(item["detail"]["delivery"]["state"], "no_target_host")

    def test_warning_gone_once_target_host_points_here(self):
        engine = self._engine()
        plan = config_push.dry_run(
            engine, client_id=1, client_name="tester", ticket_id="T-delivery-2",
            switch_ids=[319], address="", user="u2", keys=None, now=NOW,
            reader=lambda switch: _facts(_with_target_host(RECV)),
            pack_id="snmp-link-trap", risk_confirmed=True)
        self.assertEqual(plan["items"][0]["warnings"], [])


class VerifyWarningTests(unittest.TestCase):
    """复核只读重读后同样要带这句话；pack 1 不重复说（它自己判 target-host）。"""

    def setUp(self):
        self._recv = patch("netpulse.app_settings.receive_address", return_value=RECV)
        self._recv.start()
        self.addCleanup(self._recv.stop)

    def test_link_pack_verify_warns(self):
        from netpulse.config_push import _trap_verify_checks
        facts = _facts()
        checks = _trap_verify_checks(cp.SNMP_LINK_TRAP, facts, address="", user="u2",
                                     firmware="V100R006C05")
        # 三项 blocking 都成立 —— 与现场一致（核对「通过」但送不到）。
        self.assertTrue(all(c["ok"] for c in checks if c.get("blocking")))
        warnings = config_push._delivery_warnings(facts.config_text, checks)
        self.assertEqual(len(warnings), 1)
        self.assertIn("target-host", warnings[0])

    def test_trap_target_pack_does_not_duplicate(self):
        from netpulse.config_push import _trap_verify_checks
        facts = _facts()
        checks = _trap_verify_checks(cp.TRAP_TARGET, facts, address=RECV, user="u2",
                                     firmware="V100R006C05")
        self.assertTrue(any(c["key"] == "target_host" and c["blocking"] for c in checks))
        self.assertEqual(config_push._delivery_warnings(facts.config_text, checks), [])

    def test_pack2_verify_does_not_claim_notify_view_when_group_line_lacks_it(self):
        """§30.26：group 行没有 notify-view、但 `mib-view … iso` 覆盖整棵树。

        `_trap_verify_checks` 的 `view_ok` 来自 `sc.trap_capability().missing`；
        离线判据原来拿「视图覆盖」冒充「group 行就绪」，于是 pack-2 的
        blocking `notify_view` 会虚报通过，而真机 `plan()` 是
        `missing_notify_view` refused。判据对齐后这里必须是 False。
        """
        from netpulse.config_push import _trap_verify_checks

        config = CONFIG_24121.replace(
            " read-view HWview notify-view HWview", " read-view HWview")
        facts = _facts(config=config)
        checks = _trap_verify_checks(cp.SNMP_LINK_TRAP, facts, address="", user="u2",
                                     firmware="V100R006C05")
        notify = next(c for c in checks if c["key"] == "notify_view")
        self.assertTrue(notify["blocking"])
        self.assertFalse(notify["ok"])
        self.assertIn("notify-view", notify["detail"]["missing"])

    def test_warning_not_added_when_no_checks_yet(self):
        """读不到设备（checks 为空）时仍要说送达——否则「没读到」会被当成没事。"""
        warnings = config_push._delivery_warnings(_facts().config_text)
        self.assertEqual(len(warnings), 1)


class ExceptionChannelEntryTests(unittest.TestCase):
    """白名单外的固件，界面上原来对 `trap-target` **没有例外通道入口**。"""

    def test_pack1_plan_refuses_without_override(self):
        # `V100R006C05` 2026-11-10 已入册，这里换一个**仍在白名单外**的固件钉同一条闸
        # （入册不许把这道闸本身取消）。
        plan = cp.TRAP_TARGET.plan(_facts(firmware="V200R008C00SPC500"),
                                   address=RECV, user="u2")
        self.assertFalse(plan.prereq.ok)
        self.assertEqual(plan.prereq.code, cp.FIRMWARE_NOT_TESTED)

    def test_pack1_plan_passes_gate_without_override_after_admission(self):
        """241.21 入册后：同样的参数不再需要例外通道，`firmware_gate_override` 不该出现。"""
        plan = cp.TRAP_TARGET.plan(_facts(), address=RECV, user="u2")
        self.assertTrue(plan.prereq.ok, plan.prereq.code)
        self.assertNotIn("firmware_gate_override", plan.prereq.detail)
        self.assertEqual(plan.commands, (
            f"snmp-agent target-host trap address udp-domain {RECV} "
            "params securityname u2 v3 privacy",))

    def test_pack1_plan_goes_through_with_override(self):
        plan = cp.TRAP_TARGET.plan(_facts(), address=RECV, user="u2",
                                   skip_firmware_gate=True)
        self.assertTrue(plan.prereq.ok)
        self.assertEqual(plan.prereq.detail.get("firmware_gate_override"),
                         "risk_confirmed")
        self.assertEqual(plan.commands, (
            f"snmp-agent target-host trap address udp-domain {RECV} "
            "params securityname u2 v3 privacy",))


if __name__ == "__main__":
    unittest.main()
