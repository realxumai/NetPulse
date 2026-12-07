"""第二个指令包 `snmp-link-trap`（B 例外通道）的单测。

判据全部来自 2026-11-07 的真机留档，不许凭印象改：
- `.26`（V200R010C00SPC600）基线 11 行 SNMP、显式 `snmp-agent trap disable`、
  IFNET `linkDown/linkUp` 均 off/off（`test/2026-11-07-trap-single-var/`）；
- `.67`（V200R021C01SPC200）feature 级 enable 被接受、撤销留残留
  （`test/2026-11-07-trap-write-67/`，B 拍板已接受残留）；
- 命令形态以 `firmware_profiles` 字典为准（feature=IFNET、交互确认）。
"""

import unittest
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session

from netpulse import config_pack as cp
from netpulse import config_push
from netpulse.errors import ApiError
from netpulse.models import Base, Switch

NOW = datetime(2026, 11, 7, 22, 30, 0)

#: `.26` 基线的 SNMP 段（单变量实验 NOTES §1 的 11 行，cipher 打码）。
CONFIG_26 = """#
snmp-agent
snmp-agent local-engineid 800007DB03C4B8B4546770
snmp-agent sys-info version v3
snmp-agent group v3 nms01 privacy read-view HWview
snmp-agent mib-view included HWview internet
snmp-agent usm-user v3 u1
snmp-agent usm-user v3 u1 group nms01
snmp-agent usm-user v3 u1 authentication-mode sha cipher <REDACTED>
snmp-agent usm-user v3 u1 privacy-mode aes128 cipher <REDACTED>
snmp-agent trap disable
#
return"""

TRAP_ALL_OFF = """--------------------------------------------------------------------------
Trap name          Default switch status   Current switch status
--------------------------------------------------------------------------
linkDown           : off                   : off
linkUp             : off                   : off
"""

GROUP_LINE_26 = "snmp-agent group v3 nms01 privacy read-view HWview"
GROUP_LINE_26_WITH_NOTIFY = GROUP_LINE_26 + " notify-view HWview"


def _26_config(*, notify_view=False, global_switch="disable"):
    lines = CONFIG_26.splitlines()
    out = []
    for line in lines:
        if line == GROUP_LINE_26 and notify_view:
            out.append(GROUP_LINE_26_WITH_NOTIFY)
            continue
        if line == "snmp-agent trap disable":
            if global_switch == "disable":
                out.append(line)
            elif global_switch == "enable":
                out.append("snmp-agent trap enable")
            continue  # global_switch is None ⇒ 不放回该行
        out.append(line)
    return "\n".join(out) + "\n"


def _26_trap_all(*, on=False):
    if not on:
        return TRAP_ALL_OFF
    return TRAP_ALL_OFF.replace(": off", ": on")


def _26_facts(**overrides):
    notify_view = overrides.pop("notify_view", False)
    global_switch = overrides.pop("global_switch", "disable")
    trap_on = overrides.pop("trap_on", False)
    base = dict(
        switch_id=111,
        name="241.26|4#3F_ICN",
        ip_address="192.127.241.26",
        vendor="huawei",
        firmware="V200R010C00SPC600",
        engine_id_db="800007DB03C4B8B4546770",
        config_text=_26_config(notify_view=notify_view, global_switch=global_switch),
        trap_all_text=_26_trap_all(on=trap_on),
        live_engine_id="SNMP local EngineID: 800007DB03C4B8B4546770",
    )
    base.update(overrides)
    return cp.DeviceFacts(**base)


PACK = cp.get_pack("snmp-link-trap")


#: `V100R006C05`（S2700 老 VRP）的 SNMP 段形态：group 行 `privacy` 后是**两个空格**、
#: 没有全局 switch 行（出厂默认开）、cipher 打码。取自 2026-11-10 `241.22` 实时读数
#: （`test/2026-11-10-trap-24122-why-refused/precheck_820.py`）。
CONFIG_OLD = """#
snmp-agent
snmp-agent local-engineid 000007DB7F00000100001DD3
snmp-agent sys-info version v3
snmp-agent group v3 nms01 privacy  read-view HWview
snmp-agent mib-view included HWview iso
snmp-agent usm-user v3 u2
snmp-agent usm-user v3 u2 group nms01
snmp-agent usm-user v3 u2 authentication-mode sha cipher <REDACTED>
snmp-agent usm-user v3 u2 privacy-mode aes128 cipher <REDACTED>
#
return"""

GROUP_LINE_OLD = "snmp-agent group v3 nms01 privacy  read-view HWview"
GROUP_LINE_OLD_WITH_NOTIFY = GROUP_LINE_OLD + " notify-view HWview"


def _old_facts(**overrides):
    base = dict(
        switch_id=820,
        name="241.22|4#1F_JY",
        ip_address="192.127.241.22",
        vendor="huawei",
        firmware="V100R006C05",
        engine_id_db="000007DB7F00000100001DD3",
        config_text=CONFIG_OLD,
        trap_all_text=TRAP_ALL_OFF,
        live_engine_id="SNMP local EngineID: 000007DB7F00000100001DD3",
    )
    base.update(overrides)
    return cp.DeviceFacts(**base)


class LinkTrapPackPlanTests(unittest.TestCase):
    def test_pack_registered_with_risk_gate_and_confirm_prompt(self):
        self.assertIn("snmp-link-trap", cp.PACKS)
        self.assertIs(PACK.requires_risk_confirmation, True)
        self.assertEqual(PACK.confirm_prompt, "[Y/N]")
        trap_target = cp.get_pack("trap-target")
        self.assertIs(trap_target.requires_risk_confirmation, False)
        self.assertIsNone(trap_target.confirm_prompt)

    def test_planned_commands_for_v200r010(self):
        plan = PACK.plan(_26_facts(), address="192.127.32.11", user="u1")
        self.assertTrue(plan.prereq.ok)
        self.assertEqual(list(plan.commands), [
            # ① notify-view 逐字追加（不重写原行）
            GROUP_LINE_26_WITH_NOTIFY,
            # ② 全局开关：现有显式 disable 行才翻转
            "snmp-agent trap enable",
            # ③ feature 开关按字典的 feature 名
            "snmp-agent trap enable feature-name IFNET",
        ])
        # 撤销只用 .26 上实测过正向形态的条目；feature 级撤销形态未验证、不收录
        self.assertEqual(list(plan.undo_commands), [
            "snmp-agent trap disable",
            GROUP_LINE_26,
        ])
        self.assertEqual(plan.prereq.detail["missing"], {
            "notify_view": True, "global_switch": True,
            "feature_switch": True, "feature_names_off": ["linkDown", "linkUp"],
        })

    def test_noop_when_all_configured(self):
        facts = _26_facts(config_text=_26_config(notify_view=True, global_switch="enable"),
                          trap_all_text=_26_trap_all(on=True))
        plan = PACK.plan(facts, address="192.127.32.11", user="u1")
        self.assertTrue(plan.prereq.ok)
        self.assertEqual(plan.noop_reason, cp.ALREADY_CONFIGURED)
        self.assertEqual(list(plan.commands), [])

    def test_no_global_command_when_line_absent(self):
        facts = _26_facts(global_switch=None)
        plan = PACK.plan(facts, address="192.127.32.11", user="u1")
        self.assertNotIn("snmp-agent trap enable", list(plan.commands))
        self.assertNotIn("snmp-agent trap disable", list(plan.undo_commands))

    def test_partial_state_only_sends_missing_parts(self):
        # notify-view 已在、全局已是 enable：只发 feature 开关，undo 为空
        facts = _26_facts(config_text=_26_config(notify_view=True, global_switch="enable"))
        plan = PACK.plan(facts, address="192.127.32.11", user="u1")
        self.assertEqual(list(plan.commands),
                         ["snmp-agent trap enable feature-name IFNET"])
        self.assertEqual(list(plan.undo_commands), [])

    def test_firmware_outside_write_evidence_is_refused(self):
        # V200R024 在 pack 1 的白名单里，但**不在本包**的白名单里——两包证据不互推
        facts = _26_facts(firmware="V200R024C00SPC500")
        plan = PACK.plan(facts, address="192.127.32.11", user="u1")
        self.assertFalse(plan.prereq.ok)
        self.assertEqual(plan.prereq.code, cp.FIRMWARE_NOT_TESTED)

    def test_pack2_whitelist_ratchet(self):
        """钉住本包入册的固件串：增删都必须是有实测留档的决定，不许顺手改。

        `V100R006C05` 2026-11-10 入册，证据是 group 行在 `241.22` 上两轮零残留
        （`test/2026-11-10-trap-24122-why-refused/run_group_820.json`）。
        """
        self.assertEqual(sorted(PACK.tested_firmwares), [
            "V100R006C05", "V200R010C00SPC600", "V200R021C01SPC200"])

    def test_v100r006c05_plan_and_missing_ifnet_undo(self):
        """老固件（缺 notify-view、IFNET off、全局无显式行）会发什么、能撤什么。

        **`undo_commands` 只有 group 行一条**——IFNET 的撤销形态两代否证，
        语义回滚靠全局 disable、零残留靠重启，这条约束必须留在用例里，
        否则很容易被"顺手补一条 undo"的人改回去。
        """
        facts = _old_facts()
        plan = PACK.plan(facts, address="", user="u2")
        self.assertTrue(plan.prereq.ok)
        self.assertEqual(list(plan.commands), [
            GROUP_LINE_OLD_WITH_NOTIFY,
            "snmp-agent trap enable feature-name IFNET",
        ])
        self.assertEqual(list(plan.undo_commands), [GROUP_LINE_OLD])
        self.assertEqual(plan.prereq.detail["missing"], {
            "notify_view": True, "global_switch": False,
            "feature_switch": True, "feature_names_off": ["linkDown", "linkUp"],
        })

    def test_v100r006c05_is_not_exempt_from_risk_confirmation(self):
        """入白名单**只**免除 `firmware_not_tested`，不免除票据的风险确认。

        本包恒 `requires_risk_confirmation=True`：即使固件已入册，
        没有 `risk_confirmed=true` 的票据仍然 400。
        """
        self.assertIn("V100R006C05", PACK.tested_firmwares)
        self.assertIs(PACK.requires_risk_confirmation, True)

    def test_group_without_read_view_is_refused(self):
        config = _26_config().replace(
            "read-view HWview", "").replace(GROUP_LINE_26,
                                            "snmp-agent group v3 nms01 privacy")
        plan = PACK.plan(_26_facts(config_text=config),
                         address="192.127.32.11", user="u1")
        self.assertFalse(plan.prereq.ok)
        self.assertEqual(plan.prereq.code, cp.VIEW_NOT_COVERING_TRAP)

    def test_view_not_covering_trap_oids_is_refused(self):
        config = _26_config().replace(
            "snmp-agent mib-view included HWview internet",
            "snmp-agent mib-view included HWview 2.3.4")
        plan = PACK.plan(_26_facts(config_text=config),
                         address="192.127.32.11", user="u1")
        self.assertFalse(plan.prereq.ok)
        self.assertEqual(plan.prereq.code, cp.VIEW_NOT_COVERING_TRAP)

    def test_readback_ok_requires_fully_configured_state(self):
        class FakeDev:
            def __init__(self, facts):
                self.facts = facts

            def read_facts(self):
                return self.facts

        good = PACK.readback_ok(FakeDev(_26_facts(
            config_text=_26_config(notify_view=True, global_switch="enable"),
            trap_all_text=_26_trap_all(on=True))), address="192.127.32.11", user="u1")
        self.assertTrue(good[0])

        partial = PACK.readback_ok(FakeDev(_26_facts()), address="192.127.32.11", user="u1")
        self.assertFalse(partial[0])
        self.assertEqual(partial[1]["reason"], "readback_mismatch")


class FingerprintRiskFlagTests(unittest.TestCase):
    def test_trap_target_fingerprint_binds_flag_when_passed(self):
        # 指纹兼容语义：**不传确认位（False）时与历史票据逐字节一致**；
        # 一旦显式传 True，确认位进指纹——「确认前/后」是两张票，无论哪个包。
        base = config_push.fingerprint(switch_ids=[111], address="192.127.32.11", user="u1")
        self.assertEqual(base, config_push.fingerprint(
            switch_ids=[111], address="192.127.32.11", user="u1", risk_confirmed=False))
        self.assertNotEqual(base, config_push.fingerprint(
            switch_ids=[111], address="192.127.32.11", user="u1", risk_confirmed=True))

    def test_link_trap_fingerprint_binds_risk_flag(self):
        pack = cp.get_pack("snmp-link-trap")
        no = config_push.fingerprint(switch_ids=[111], address="192.127.32.11",
                                     user="u1", pack=pack, risk_confirmed=False)
        yes = config_push.fingerprint(switch_ids=[111], address="192.127.32.11",
                                      user="u1", pack=pack, risk_confirmed=True)
        self.assertNotEqual(no, yes)
        # 与 trap-target 的指纹也必须不同（包 id 不同）
        self.assertNotEqual(yes, config_push.fingerprint(
            switch_ids=[111], address="192.127.32.11", user="u1"))

    def test_pack1_firmware_gate_override_via_risk_confirmed(self):
        """例外通道的第二种用法：`risk_confirmed` 豁免 pack-1 的固件白名单。

        用未入册的 R022 作反例（R010 已于 2026-11-29 完成三段闭环入册）。
        顺序是硬前提：**先 pack 2 补 notify-view，pack 1 才可能通过前置**
        （pack-1 的语义是「其余全就绪、只差目的地」，缺 notify-view 照旧拒绝）。"""
        trap_target = cp.get_pack("trap-target")
        unknown = _26_facts(firmware="V200R022C00SPC500")
        gated = trap_target.plan(unknown, address="192.127.32.11", user="u1")
        self.assertEqual(gated.prereq.code, cp.FIRMWARE_NOT_TESTED)

        # 例外通道跳过固件闸后，pack-1 的其余前置照常生效：
        # pack-2 未跑（缺 notify-view）→ 仍拒绝；
        skipped = trap_target.plan(unknown, address="192.127.32.11", user="u1",
                                   skip_firmware_gate=True)
        self.assertEqual(skipped.prereq.code, cp.MISSING_NOTIFY_VIEW)

        # pack-2 跑完后（notify-view 在、开关已开）→ 通过并给出 target-host 命令
        after_pack2 = trap_target.plan(
            _26_facts(firmware="V200R022C00SPC500", notify_view=True,
                      global_switch="enable", trap_on=True),
            address="192.127.32.11", user="u1", skip_firmware_gate=True)
        self.assertTrue(after_pack2.prereq.ok)
        self.assertEqual(after_pack2.prereq.detail.get("firmware_gate_override"),
                         "risk_confirmed")
        self.assertEqual(list(after_pack2.commands),
                         ["snmp-agent target-host trap address udp-domain "
                          "192.127.32.11 params securityname u1 v3 privacy"])

    def test_pack1_fingerprint_unchanged_without_flag(self):
        # 不传确认位时指纹与历史票据逐字节兼容（豁免只在 True 时编进指纹）
        base = config_push.fingerprint(switch_ids=[3172], address="192.127.32.11",
                                       user="u1")
        self.assertEqual(base, config_push.fingerprint(
            switch_ids=[3172], address="192.127.32.11", user="u1",
            risk_confirmed=False))


class DryRunRiskGateTests(unittest.TestCase):
    """异常通道的闸门：不带确认位 400；确认位进指纹与票据。"""

    def setUp(self):
        import os
        from unittest.mock import patch

        self._env = patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"})
        self._env.start()
        self.addCleanup(self._env.stop)

    def _engine(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(Switch(
                id=111, name="241.26|4#3F_ICN", ip_address="192.127.241.26",
                vendor="huawei", firmware_version="V200R010C00SPC600",
                snmp_engine_id="800007DB03C4B8B4546770", is_active=True))
            session.commit()
        return engine

    def _dry_run(self, engine, *, risk_confirmed=False, reader=None, ticket_id="T-link-1"):
        return config_push.dry_run(
            engine, client_id=1, client_name="tester", ticket_id=ticket_id,
            switch_ids=[111], address="192.127.32.11", user="u1", keys=None,
            now=NOW, reader=reader, pack_id="snmp-link-trap",
            risk_confirmed=risk_confirmed)

    def test_without_risk_confirmation_is_400(self):
        with self.assertRaises(ApiError) as ctx:
            self._dry_run(None)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.message, "risk_confirmation_required")

    def test_unknown_pack_is_400(self):
        with self.assertRaises(ApiError) as ctx:
            config_push.dry_run(
                None, client_id=1, client_name="tester", ticket_id="T-x",
                switch_ids=[111], address="192.127.32.11", user="u1", keys=None,
                now=NOW, pack_id="no-such-pack")
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.message, "pack")

    def test_planned_ticket_carries_risk_confirmed(self):
        engine = self._engine()
        plan = self._dry_run(engine, risk_confirmed=True,
                             reader=lambda switch: _26_facts())
        self.assertTrue(plan["risk_confirmed"])
        self.assertEqual(plan["summary"]["planned"], 1)
        commands = plan["items"][0]["commands"]
        self.assertEqual(commands, [
            GROUP_LINE_26_WITH_NOTIFY,
            "snmp-agent trap enable",
            "snmp-agent trap enable feature-name IFNET",
        ])


class SendConfigLineConfirmTests(unittest.TestCase):
    """通道的交互应答：**只在回显真出现提示时才补发 Y**（不猜固件）。"""

    class FakeConn:
        def __init__(self, script):
            self.script = list(script)
            self.calls = []

        def send_command_timing(self, cmd, read_timeout=6):
            self.calls.append(cmd)
            return self.script.pop(0) if self.script else ""

    def test_answers_y_only_when_prompt_appears(self):
        from netpulse.enforce_exec import NetmikoChannel

        conn = self.FakeConn([
            "Enter system view commands...",           # system-view
            "Warning: All switches... Continue? [Y/N]:",  # 命令回弹确认
            "Info: Succeeded in turning on the trap.",    # Y 之后的回显
            "", "", "",
        ])
        echo = NetmikoChannel(conn).send_config_line(
            "snmp-agent trap enable", confirm_prompt="[Y/N]")
        self.assertIn("Warning", echo)
        self.assertIn("Succeeded", echo)
        self.assertEqual(conn.calls, [
            "system-view", "snmp-agent trap enable", "Y", "return", "return"])

    def test_no_answer_when_prompt_absent(self):
        from netpulse.enforce_exec import NetmikoChannel

        conn = self.FakeConn([
            "Enter system view commands...",
            "Info: Succeeded in turning on the trap.",
            "", "", "",
        ])
        NetmikoChannel(conn).send_config_line(
            "snmp-agent trap enable feature-name IFNET", confirm_prompt="[Y/N]")
        self.assertEqual(conn.calls, [
            "system-view", "snmp-agent trap enable feature-name IFNET",
            "return", "return"])

    def test_default_behaviour_unchanged_without_confirm_prompt(self):
        from netpulse.enforce_exec import NetmikoChannel

        conn = self.FakeConn([
            "Enter system view commands...",
            "Warning: All switches... Continue? [Y/N]:",  # 弹了确认，但没传 prompt
            "", "", "",
        ])
        NetmikoChannel(conn).send_config_line("snmp-agent trap enable")
        self.assertNotIn("Y", conn.calls)


class AddressRequirementTests(unittest.TestCase):
    """§30.13：不需要 target-host 的包不该被 IPv4 地址校验拦住。

    现场事故（2026-11-09）：产品未配置 `TRAP_RECEIVE_ADDRESS`，能力自检页
    「在此下发」对 `.26`（R010，只缺 IFNET）预选 `snmp-link-trap`，界面**不显示**
    地址输入框，但旧版 `_normalize_inputs()` 对所有包都强制
    `validate_target(\"\")` ⇒ 400 `target_address`；前端文案表没这个码，红条里
    只印出一个英文字段名，用户完全不知道该做什么。
    """

    def test_pack_declares_whether_it_writes_a_target_host(self):
        self.assertTrue(cp.TRAP_TARGET.needs_target_address)
        self.assertFalse(cp.SNMP_LINK_TRAP.needs_target_address)

    def test_trap_target_still_requires_a_valid_ipv4(self):
        """补 target-host 的包：地址必填，原判据一字未松。"""
        with self.assertRaises(ApiError) as ctx:
            config_push._normalize_inputs("T-1", [111], "", "u1",
                                          pack=cp.TRAP_TARGET)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.message, "target_address")

    def test_link_trap_accepts_empty_or_missing_address(self):
        for address in ("", None, "   "):
            out = config_push._normalize_inputs(
                "T-2", [111], address, "u1", pack=cp.SNMP_LINK_TRAP)
            self.assertEqual(out[2], "")

    def test_link_trap_still_rejects_dirty_address_and_user(self):
        """放宽的是「必填」，不是「合法性」：脏地址与脏 user 仍拦。"""
        for address, user, code in (
            ("not-an-ip", "u1", "target_address"),
            ("999.1.1.1", "u1", "target_address"),
            ("", "u 1", "security_name"),
            ("", "", "security_name"),
        ):
            with self.assertRaises(ApiError) as ctx:
                config_push._normalize_inputs(
                    "T-3", [111], address, user, pack=cp.SNMP_LINK_TRAP)
            self.assertEqual(ctx.exception.message, code)

    def test_unknown_pack_defaults_to_strict(self):
        """没有声明 `needs_target_address` 的包按最严处理，别悄悄放行。"""
        with self.assertRaises(ApiError) as ctx:
            config_push._normalize_inputs("T-4", [111], "", "u1", pack=object())
        self.assertEqual(ctx.exception.message, "target_address")

    def test_no_pack_argument_uses_the_module_default_instead_of_crashing(self):
        """§30.26：`config_pack` 没有 `PACK` 这个属性。

        原代码 `pack = pack or cp.PACK`，只因唯一调用点总是传 `pack` 才靠短路
        侥幸没炸。不传参时按本模块的默认包（trap-target，地址必填）走严格校验，
        不许冒出 `AttributeError` 被上层吞成 `device_unreachable`。
        """
        self.assertFalse(hasattr(cp, "PACK"))
        with self.assertRaises(ApiError) as ctx:
            config_push._normalize_inputs("T-5", [111], "", "u1")
        self.assertEqual(ctx.exception.message, "target_address")
        out = config_push._normalize_inputs(
            "T-6", [111], "192.127.32.11", "u1")
        self.assertEqual(out[2], "192.127.32.11")

    def test_dry_run_without_receive_address_produces_a_plan(self):
        """端到端：.26 + link-trap + 空地址 + 风险确认，能拿到走查计划而不是 400。

        全程离线：`reader` 注入 `.26` 基线快照，不连设备、不写达梦。
        """
        import os
        from unittest.mock import patch

        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool)
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(Switch(
                id=111, name="241.26|4#3F_ICN", ip_address="192.127.241.26",
                vendor="huawei", firmware_version="V200R010C00SPC600",
                snmp_engine_id="800007DB03C4B8B4546770", is_active=True))
            session.commit()
        with patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            plan = config_push.dry_run(
                engine, client_id=1, client_name="tester",
                ticket_id="T-empty-addr", switch_ids=[111],
                address="", user="u1", keys=None, now=NOW,
                reader=lambda switch: _26_facts(), pack_id="snmp-link-trap",
                risk_confirmed=True)
        self.assertEqual(plan["pack"], "snmp-link-trap")
        self.assertEqual(plan["target_address"], "")
        self.assertEqual(plan["summary"]["planned"], 1)
        # 空地址不该混进任何命令：本包补的是 notify-view / 全局 / IFNET。
        for command in plan["items"][0]["commands"]:
            self.assertNotIn("target-host", command)
        engine.dispose()


class TargetEntriesReuseTests(unittest.TestCase):
    """§30.28 D5：`target_present` / `target_conflict` 接受已解析 entries，
    与「不传 entries 自己解析」结果全等。"""

    CONFIG = """#
snmp-agent target-host trap address udp-domain 192.127.32.11 params securityname u2 v3 privacy
#"""

    def test_present_with_entries_matches_without(self):
        entries = cp.target_host_entries(self.CONFIG)
        self.assertTrue(cp.target_present(self.CONFIG, address="192.127.32.11",
                                          user="u2"))
        self.assertTrue(cp.target_present(self.CONFIG, address="192.127.32.11",
                                          user="u2", entries=entries))
        self.assertFalse(cp.target_present(self.CONFIG, address="1.2.3.4",
                                           user="u2", entries=entries))

    def test_conflict_with_entries_matches_without(self):
        entries = cp.target_host_entries(self.CONFIG)
        self.assertIsNone(cp.target_conflict(self.CONFIG, address="192.127.32.11",
                                             user="u2"))
        self.assertIsNone(cp.target_conflict(self.CONFIG, address="192.127.32.11",
                                             user="u2", entries=entries))
        # 形态不同（inform）仍是冲突
        inform_config = self.CONFIG.replace("trap", "inform")
        inform_entries = cp.target_host_entries(inform_config)
        self.assertIsNotNone(cp.target_conflict(inform_config, address="192.127.32.11",
                                                user="u2", entries=inform_entries))

    def test_entries_are_parsed_once_in_prerequisites(self):
        """`ConfigPack.prerequisites` 里 target-host 只解析一次（不是三遍）。
        用 mock 包一层 `target_host_entries` 数调用次数。"""
        from unittest import mock

        # 完整前置 + 一条 target-host 行，让 prerequisites 一路走到 target 判据。
        config = _26_config(notify_view=True) + \
            "snmp-agent target-host trap address udp-domain 192.127.32.11 "
        "params securityname u1 v3 privacy\n"
        facts = _26_facts(notify_view=True, config_text=config, trap_on=True)
        pack = cp.TRAP_TARGET
        with mock.patch.object(cp, "target_host_entries",
                               wraps=cp.target_host_entries) as spy:
            pack.prerequisites(facts, address="192.127.32.11", user="u1",
                               skip_firmware_gate=True)
        self.assertEqual(spy.call_count, 1,
                         "target-host entries 应只解析一次，供 conflict/present 复用")


if __name__ == "__main__":
    unittest.main()
