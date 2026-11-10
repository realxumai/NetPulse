"""下发后读回的两类缺陷 —— 2026-11-10 `241.21` 真机事故的回归（§30.17）。

**现场事实**（只读取证，见 `test/2026-11-10-trap-readback-24121/NOTES.md`）：
`241.21`（S2700 / `V100R006C05`）**不在** `snmp-link-trap` 的写入白名单里，
走的是例外通道（`risk_confirmed`）。两条命令都被设备接受——running config 里
`notify-view HWview` 已追加、`display snmp-agent trap all` 的 IFNET 12 条
`Current` 全是 `on`——票据却记 `failed / readback_mismatch`，界面显示
「命令回显正常但读回三项不一致」。

两个**互相独立**的缺陷：
① `LinkTrapPack.readback_ok()` 重跑 `plan()` 时没带写前的固件白名单豁免
   ⇒ 白名单外的固件写成功了也永远判 `firmware_not_tested`；
② 读回的任何一种不通过都被折成 `readback_mismatch`，而这句中文对
   pack 2（判据是「还有没有剩余动作」，不是三项）和「读回没判出结论」
   都是**假的**。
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
from netpulse.models import ApiIdempotency, Base, Switch

NOW = datetime(2026, 11, 10, 0, 14, 58)

#: 「两个 trap 包都没入册」的固件：本例用它当**反面样本**。
#:
#: **不能再写 `V100R006C05`**——2026-11-10 它进了 pack-2 白名单
#: （group 行在 `241.22` 上两轮零残留，V7 §30.25），于是「未测试固件」
#: 这个假设不成立，`test_without_exemption_firmware_gate_blocks_readback`
#: 直接翻成 `True is not false`。上一次 pack-1 入册同一串时也是这么翻的
#: （见 `test_trap_readiness` 改用本串钉闸）。选串判据：**不在 `TRAP_TESTED_FIRMWARES`
#: 也不在 `LINK_TRAP_TESTED_FIRMWARES` 里**，且确实在册（有档案、无写证据）。
FW_UNTESTED = "V200R008C00SPC500"

GROUP_LINE = "snmp-agent group v3 nms01 privacy  read-view HWview"
GROUP_LINE_NOTIFY = GROUP_LINE + " notify-view HWview"

#: 与设备原文同形的最小片段（cipher 打码；engineID 用假值，勿照抄现场）。
CONFIG_241_21 = f"""#
snmp-agent
snmp-agent local-engineid 000007DB7F0000010000AAAA
snmp-agent sys-info version v3
{GROUP_LINE}
snmp-agent mib-view included HWview internet
snmp-agent usm-user v3 u2
snmp-agent usm-user v3 u2 group nms01
snmp-agent usm-user v3 u2 authentication-mode sha cipher <REDACTED>
snmp-agent usm-user v3 u2 privacy-mode des56 cipher <REDACTED>
#
return"""

TRAP_ALL_OFF = """--------------------------------------------------------------------------
Feature name: IFNET
Trap number : 2
--------------------------------------------------------------------------
Trap name                       Default switch status   Current switch status
linkDown                        off                     off
linkUp                          off                     off
"""

TRAP_ALL_ON = TRAP_ALL_OFF.replace("off                     off", "off                     on")


def _facts(*, notify_view=False, trap_on=False, config_text=None, user="u2"):
    if config_text is None:
        config_text = (CONFIG_241_21.replace(GROUP_LINE, GROUP_LINE_NOTIFY)
                       if notify_view else CONFIG_241_21)
    return cp.DeviceFacts(
        switch_id=319,
        name="241.21|4#1F_LT",
        ip_address="192.127.241.21",
        vendor="huawei",
        firmware=FW_UNTESTED,
        engine_id_db="000007DB7F0000010000AAAA",
        config_text=config_text,
        trap_all_text=TRAP_ALL_ON if trap_on else TRAP_ALL_OFF,
        live_engine_id="SNMP local EngineID: 000007DB7F0000010000AAAA",
    )


LINK = cp.get_pack("snmp-link-trap")
TARGET = cp.get_pack("trap-target")


class ReadbackGateTests(unittest.TestCase):
    """缺陷 ①：豁免必须与写前同口径。"""

    class FakeLinkDev:
        def __init__(self, facts):
            self.facts = facts

        def read_facts(self):
            return self.facts

    def test_exception_channel_readback_keeps_firmware_exemption(self):
        """写成功了（三块就绪）就要判通过，哪怕固件不在白名单里。"""
        dev = self.FakeLinkDev(_facts(notify_view=True, trap_on=True))
        ok, detail = LINK.readback_ok(dev, address="192.127.32.11", user="u2",
                                      skip_firmware_gate=True)
        self.assertTrue(ok, detail)
        self.assertTrue(detail["all_configured"])
        self.assertEqual(detail["detail"]["firmware_gate_override"], "risk_confirmed")

    def test_without_exemption_firmware_gate_blocks_readback(self):
        """这条钉住**为什么**要传这个参数：不传就永远是 `firmware_not_tested`。"""
        dev = self.FakeLinkDev(_facts(notify_view=True, trap_on=True))
        ok, detail = LINK.readback_ok(dev, address="192.127.32.11", user="u2")
        self.assertFalse(ok)
        self.assertEqual(detail["reason"], cp.FIRMWARE_NOT_TESTED)

    def test_trap_target_readback_accepts_same_signature(self):
        """pack 1 的读回只比对 target-host 三项，白名单不参与；签名必须同构。"""
        line = ("snmp-agent target-host trap address udp-domain 192.127.32.11 "
                "params securityname u2 v3 privacy")

        class FakeTargetDev:
            def read_targets(self):
                return (f"Target-host NO. 1\n  Ip-address : 192.127.32.11\n"
                        f"  Port       : 162\n  Type       : trap\n  Version    : v3\n"
                        f"  Level      : Privacy\n  Security name : u2\n"
                        f"  {line}\n")

        ok, _ = TARGET.readback_ok(FakeTargetDev(), address="192.127.32.11", user="u2",
                                   skip_firmware_gate=True)
        self.assertTrue(ok)

    def test_pack2_still_fails_when_something_is_still_missing(self):
        """豁免**不是**放行：写后还剩动作，照样不许当成功。"""
        dev = self.FakeLinkDev(_facts(notify_view=False, trap_on=False))
        ok, detail = LINK.readback_ok(dev, address="192.127.32.11", user="u2",
                                      skip_firmware_gate=True)
        self.assertFalse(ok)
        self.assertEqual(detail["reason"], cp.READBACK_MISMATCH)
        self.assertTrue(detail["remaining_commands"])


class ReadbackReasonTests(unittest.TestCase):
    """缺陷 ②：只有真的比对过，才允许说「不一致」。"""

    def test_compared_codes_stay_mismatch(self):
        self.assertEqual(cp.readback_reason({"reason": "fields_mismatch"}),
                         cp.READBACK_MISMATCH)
        self.assertEqual(cp.readback_reason({"reason": "readback_mismatch"}),
                         cp.READBACK_MISMATCH)

    def test_unjudged_codes_become_blocked(self):
        for code in ("empty_readback", "short_readback", cp.FIRMWARE_NOT_TESTED,
                     cp.ENGINE_ID_UNREADABLE, None):
            self.assertEqual(cp.readback_reason({"reason": code}), cp.READBACK_BLOCKED,
                             repr(code))

    def test_guidance_text_does_not_promise_three_items_for_link_pack(self):
        text = cp.guidance(cp.READBACK_MISMATCH)
        self.assertIn("snmp-link-trap", text, "pack 2 的判据不是三项，说明里要写清")
        self.assertIn("readback_blocked", cp.GUIDANCE)
        self.assertIn("不是「配置不一致」", cp.guidance(cp.READBACK_BLOCKED))


class ApplyOnUntestedFirmwareTests(unittest.TestCase):
    """端到端（sqlite + 假设备）：例外通道在**白名单外**的固件上要能判成功。"""

    class LinkDev:
        """写前读 A、写过之后读 B；`echo` 可注入。"""

        def __init__(self, before, after, *, echo=""):
            self.before, self.after, self.echo = before, after, echo
            self.sent = []

        def read_facts(self):
            return self.after if self.sent else self.before

        def send_config_line(self, command, *, confirm_prompt=None):
            self.sent.append((command, confirm_prompt))
            return self.echo

        def read_config(self):
            return (self.after if self.sent else self.before).config_text

        def close(self):
            pass

    class FakeLock:
        def try_acquire(self, switch_id):
            return True

        def renew_failed(self, switch_id):
            return False

        def release(self, switch_id):
            pass

    class FakeRenewer:
        def start(self):
            pass

        def stop(self):
            pass

        def track(self, switch_id):
            pass

        def untrack(self, switch_id):
            pass

    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            session.add(Switch(
                id=319, name="241.21|4#1F_LT", ip_address="192.127.241.21",
                vendor="huawei", firmware_version=FW_UNTESTED,
                snmp_engine_id="000007DB7F0000010000AAAA", is_active=True))
            session.commit()
        self.env = patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"})
        self.env.start()
        self._wait = config_push.LOCK_WAIT_SEC
        config_push.LOCK_WAIT_SEC = 0

    def tearDown(self):
        config_push.LOCK_WAIT_SEC = self._wait
        self.env.stop()
        self.engine.dispose()

    def _ticket(self, before, *, risk_confirmed=True):
        return config_push.dry_run(
            self.engine, client_id=7, client_name="ops-client",
            ticket_id="T-24121-1", switch_ids=[319], address="192.127.32.11",
            user="u2", keys=None, now=NOW, reader=lambda sw: before,
            pack_id="snmp-link-trap", risk_confirmed=risk_confirmed)

    def _apply(self, plan, device):
        with Session(self.engine) as session:
            row = session.scalars(select(ApiIdempotency)).one()
            row.op_state = "applying"
            session.commit()
        return config_push.apply_ticket(
            self.engine, client_id=7, ticket_id=plan["ticket_id"],
            digest=plan["dry_run_digest"], keys=None, now=NOW,
            session_factory=lambda switch: device,
            lock=self.FakeLock(), renewer_factory=lambda _lock: self.FakeRenewer())

    def test_written_on_untested_firmware_is_applied_not_failed(self):
        plan = self._ticket(_facts())
        self.assertEqual(plan["items"][0]["state"], "planned")
        self.assertTrue(plan["risk_confirmed"])
        device = self.LinkDev(_facts(), _facts(notify_view=True, trap_on=True))
        result = self._apply(plan, device)

        item = result["items"][0]
        self.assertEqual(result["op_state"], "applied", item.get("reason_text"))
        self.assertEqual(item["state"], "applied")
        self.assertIsNone(item["reason"])
        # 两条命令：补 notify-view + 打 IFNET 开关（这代固件展开成 12 条 trap-name 行）
        self.assertEqual([cmd for cmd, _ in device.sent], [
            GROUP_LINE_NOTIFY, "snmp-agent trap enable feature-name IFNET"])
        # 豁免留痕：票据里能看到「这张票跳过了白名单」
        self.assertEqual(item["detail"]["readback"]["detail"]["firmware_gate_override"],
                         "risk_confirmed")

    def test_still_missing_after_write_is_mismatch_with_link_wording(self):
        plan = self._ticket(_facts())
        device = self.LinkDev(_facts(), _facts())        # 写完设备没变
        result = self._apply(plan, device)
        item = result["items"][0]
        self.assertEqual(item["state"], "failed")
        self.assertEqual(item["reason"], cp.READBACK_MISMATCH)
        self.assertIn("snmp-link-trap", item["reason_text"])
        self.assertNotIn("三项不一致", item["reason_text"])

    def test_readback_blocked_carries_the_code_in_the_sentence(self):
        """读回时前置没了（例如 usm-user 被删）⇒ 说「没判出结论」+ 带码，不说「不一致」。"""
        plan = self._ticket(_facts())
        gone = CONFIG_241_21.replace("snmp-agent usm-user v3 u2\n", "").replace(
            "snmp-agent usm-user v3 u2 group nms01\n", "").replace(
            "snmp-agent usm-user v3 u2 authentication-mode sha cipher <REDACTED>\n",
            "").replace("snmp-agent usm-user v3 u2 privacy-mode des56 cipher <REDACTED>\n",
                        "")
        device = self.LinkDev(_facts(), _facts(config_text=gone))
        result = self._apply(plan, device)
        item = result["items"][0]
        self.assertEqual(item["state"], "failed")
        self.assertEqual(item["reason"], cp.READBACK_BLOCKED)
        self.assertIn(cp.USM_USER_MISSING, item["reason_text"])
        self.assertEqual(item["detail"]["readback"]["reason"], cp.USM_USER_MISSING)


if __name__ == "__main__":
    unittest.main()
