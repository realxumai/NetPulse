"""钉住 `trap_readiness` 与 `config_pack` 的两处老 VRP 判据。

## 这些用例的来源是 2026-11-07 的一次只读取证

对 77 份最新 `config_backups` 逐台解析，发现两处**误判**（都是「配置明明是对的、
产品代码说它不对」），以及一处把全网过度简化的旧结论：

- 3 台老 VRP 的 `usm-user v3 u2 nms01 …` 省略 `group` 关键字，旧解析器报
  `usm_user_not_in_group`；**而且用户名是 `u2` 不是 `u1`**，调用方传错用户名是另一回事。
- 同 3 台的 `mib-view included HWview iso`，`iso` 是全 MIB 树根，旧别名表漏了它，
  报 `view_not_covering_trap`。
- 「77 台只缺 `notify-view` 一个参数」不成立：3 台（851/853/2876）连 `read-view`
  和 `mib-view` 行都没有，补一行**无处可指**。

**最要紧的是别把「修解析」做成「扩大下发面」**：修完以后，缺 `notify-view` 的
设备仍必须 `refused`，老 VRP 仍必须被固件白名单挡住。下面 `NoExpansionTests`
整组就是为这个存在的。
"""

import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from netpulse import config_pack as cp
from netpulse import trap_readiness as tr
from netpulse.models import ConfigBackup, Switch

NOW = datetime(2026, 11, 7, 3, 0, tzinfo=timezone.utc)

#: `.27` 在 10-28 那份备份里的真实形态（尚未人工补 notify-view）。
MAIN_CONFIG = """#
sysname 241.27
snmp-agent sys-info version v3
snmp-agent group v3 nms01 privacy read-view HWview
snmp-agent mib-view included HWview internet
snmp-agent mib-view included HWview lldpRemEntry
snmp-agent usm-user v3 u1
snmp-agent usm-user v3 u1 group nms01
snmp-agent usm-user v3 u1 authentication-mode sha cipher xxx
"""

#: `id=319` 的真实形态：行首缩进、双空格、省略 `group` 关键字、`iso` 视图、`u2`。
LEGACY_CONFIG = """#
 sysname 241.21|4#1F_LT
 snmp-agent sys-info version v3
 snmp-agent group v3 nms01 privacy  read-view HWview
 snmp-agent mib-view included HWview iso
 snmp-agent usm-user v3 u2 nms01 authentication-mode sha cipher xxx privacy-mode des56 cipher yyy
"""

#: `id=851` 的真实形态：group 行连 `read-view` 都没有，全份配置没有 `mib-view`。
NO_VIEW_CONFIG = """#
sysname 241.35|17-1#_ZL
snmp-agent sys-info version v3
snmp-agent group v3 nms01 privacy
snmp-agent usm-user v3 u1
snmp-agent usm-user v3 u1 group nms01
"""

PRESENT_CONFIG = MAIN_CONFIG.replace(
    "snmp-agent group v3 nms01 privacy read-view HWview",
    "snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview")


class LegacySyntaxTests(unittest.TestCase):
    def test_old_vrp_omits_the_group_keyword(self):
        self.assertEqual(cp.usm_user_group(LEGACY_CONFIG, "u2"), "nms01")

    def test_mainstream_syntax_still_works(self):
        self.assertEqual(cp.usm_user_group(MAIN_CONFIG, "u1"), "nms01")

    def test_bare_user_line_is_not_a_group(self):
        """`snmp-agent usm-user v3 u1` 单独一行只有 4 个 token，不能读出组名。"""
        self.assertIsNone(cp.usm_user_group(
            "snmp-agent usm-user v3 u1\n", "u1"))

    def test_auth_mode_token_is_not_a_group(self):
        """用户名后面直接跟认证参数 ⇒ 没有组名，不能把 `authentication-mode` 当组名。"""
        self.assertIsNone(cp.usm_user_group(
            "snmp-agent usm-user v3 u1 authentication-mode sha cipher xxx\n", "u1"))

    def test_wrong_security_name_does_not_match(self):
        """老 VRP 用的是 `u2`。传 `u1` 仍应解析不出组，由调用方自己去改参数。"""
        self.assertIsNone(cp.usm_user_group(LEGACY_CONFIG, "u1"))


class IsoAliasTests(unittest.TestCase):
    def test_iso_covers_both_link_notifications(self):
        covered, entries = cp.view_covers_trap(LEGACY_CONFIG, "HWview")
        self.assertTrue(covered)
        self.assertEqual(entries, ["iso"])

    def test_lldp_only_still_does_not_cover(self):
        """反向用例：只有 lldpRemEntry 的 view 不许因为加了 `iso` 别名就跟着通过。"""
        text = MAIN_CONFIG.replace(
            "snmp-agent mib-view included HWview internet\n", "")
        covered, entries = cp.view_covers_trap(text, "HWview")
        self.assertFalse(covered)
        self.assertEqual(entries, ["lldpRemEntry"])

    def test_internet_still_covers(self):
        covered, _ = cp.view_covers_trap(MAIN_CONFIG, "HWview")
        self.assertTrue(covered)

    def test_nonexistent_view_is_never_covered(self):
        covered, entries = cp.view_covers_trap(NO_VIEW_CONFIG, "HWview")
        self.assertFalse(covered)
        self.assertEqual(entries, [])


class InspectTests(unittest.TestCase):
    def test_mainstream_is_a_candidate_but_not_verified(self):
        result = tr.inspect_config(MAIN_CONFIG)
        self.assertEqual(result["verdict"], tr.ONE_LINE_CANDIDATE)
        self.assertEqual(result["security_name"], "u1")
        self.assertFalse(result["legacy_usm_syntax"])
        self.assertTrue(result["view_covers_trap"])
        self.assertEqual(result["draft"],
                         "snmp-agent group v3 nms01 privacy read-view HWview "
                         "notify-view HWview")

    def test_draft_appends_without_rewriting_the_group_line(self):
        """只追加一个参数。重写整行会把别人配的 `privacy` / `read-view` 悄悄换掉。"""
        draft = tr.inspect_config(MAIN_CONFIG)["draft"]
        self.assertTrue(draft.startswith(
            "snmp-agent group v3 nms01 privacy read-view HWview"))
        self.assertIn("privacy", draft)
        self.assertIn("read-view HWview", draft)

    def test_old_vrp_is_a_candidate_and_flagged(self):
        result = tr.inspect_config(LEGACY_CONFIG)
        self.assertEqual(result["verdict"], tr.ONE_LINE_CANDIDATE)
        self.assertEqual(result["security_name"], "u2")
        self.assertTrue(result["legacy_usm_syntax"])
        self.assertTrue(result["view_covers_trap"])

    def test_no_view_needs_setup_and_has_no_draft(self):
        result = tr.inspect_config(NO_VIEW_CONFIG)
        self.assertEqual(result["verdict"], tr.NEEDS_VIEW_SETUP)
        self.assertIsNone(result["read_view"])
        self.assertIsNone(result["draft"])
        self.assertFalse(result["view_covers_trap"])

    def test_view_that_does_not_cover_needs_setup(self):
        text = MAIN_CONFIG.replace(
            "snmp-agent mib-view included HWview internet\n", "")
        result = tr.inspect_config(text)
        self.assertEqual(result["verdict"], tr.NEEDS_VIEW_SETUP)
        self.assertIsNone(result["draft"])

    def test_present_notify_view_is_not_a_candidate(self):
        result = tr.inspect_config(PRESENT_CONFIG)
        self.assertEqual(result["verdict"], tr.NOTIFY_VIEW_PRESENT)
        self.assertEqual(result["notify_view"], "HWview")
        self.assertIsNone(result.get("draft"))

    def test_no_v3_is_reported_separately(self):
        self.assertEqual(tr.inspect_config("sysname x\n")["verdict"], tr.NO_V3)

    def test_no_usm_user_is_reported_separately(self):
        text = "snmp-agent sys-info version v3\nsnmp-agent group v3 nms01 privacy\n"
        self.assertEqual(tr.inspect_config(text)["verdict"], tr.NO_USM_USER)

    def test_user_without_group_is_reported_separately(self):
        text = ("snmp-agent sys-info version v3\n"
                "snmp-agent group v3 nms01 privacy\n"
                "snmp-agent usm-user v3 u1 authentication-mode sha cipher xxx\n")
        self.assertEqual(tr.inspect_config(text)["verdict"], tr.USM_USER_NO_GROUP)

    def test_no_group_line_is_reported_separately(self):
        text = MAIN_CONFIG.replace("snmp-agent group v3 nms01 privacy read-view HWview\n", "")
        self.assertEqual(tr.inspect_config(text)["verdict"], tr.NO_GROUP_LINE)


def _facts(config_text, firmware):
    return cp.DeviceFacts(
        switch_id=319, name="sw", ip_address="192.127.241.21",
        vendor="huawei", firmware=firmware,
        engine_id_db="000007DB7F00000100000FA1",
        config_text=config_text, trap_all_text="", live_engine_id="",
    )


class NoExpansionTests(unittest.TestCase):
    """**修解析绝不能扩大下发面**。这组是本次改动的安全边界。"""

    def test_pack_registry_does_not_expand_after_the_fix(self):
        # 2026-11-07 B 拍板：`snmp-link-trap` 已注册（例外通道 = 逐台票据 +
        # risk_confirmed）。**这条钉的是「注册表不因本模块的解析修复而扩大」**：
        # 解析层修复（本文件覆盖的别名/语法）没有偷偷给任何包增加下发能力。
        # 2026-11-19：`isolate-vlan` 是第三个包，只建 VLAN 表项、与 trap 下发面无关。
        self.assertEqual(set(cp.PACKS),
                         {"trap-target", "snmp-link-trap", "isolate-vlan"})

    def test_missing_notify_view_still_refused_after_the_fix(self):
        """主力机型修好别名/语法后，缺 `notify-view` 仍必须 `refused`。"""
        result = cp.TRAP_TARGET.prerequisites(
            _facts(MAIN_CONFIG, "V200R024C00SPC500"),
            address="192.127.32.11", user="u1")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.MISSING_NOTIFY_VIEW)

    def test_old_vrp_is_still_blocked_when_firmware_is_not_whitelisted(self):
        """不在白名单的固件仍在第一道闸被拒，没变成 `planned`。

        `V100R006C05` 于 2026-11-10 入册（三段证据齐），已换成 `V200R008C00SPC500`
        继续钉这条闸——闸门本身不许因为入册而消失。
        """
        result = cp.TRAP_TARGET.prerequisites(
            _facts(LEGACY_CONFIG, "V200R008C00SPC500"),
            address="192.127.32.11", user="u2")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.FIRMWARE_NOT_TESTED)

    def test_old_vrp_24121_passes_firmware_gate_after_admission(self):
        """`V100R006C05` 入册后，固件闸不再拦它——下一步才是缺件判据。

        判据码必须往后走一格（`missing_notify_view`）：这正是「闸门顺序」的证据，
        也能挡住「入册=直接可下发」的误读（这台的 `notify-view` 还没补）。
        """
        result = cp.TRAP_TARGET.prerequisites(
            _facts(LEGACY_CONFIG, "V100R006C05"),
            address="192.127.32.11", user="u2")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.MISSING_NOTIFY_VIEW)

    def test_no_view_device_is_still_blocked_by_firmware_whitelist(self):
        result = cp.TRAP_TARGET.prerequisites(
            _facts(NO_VIEW_CONFIG, "V200R019C00SPC500"),
            address="192.127.32.11", user="u1")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, cp.FIRMWARE_NOT_TESTED)

    def test_every_row_is_non_executable_and_pending(self):
        for config in (MAIN_CONFIG, LEGACY_CONFIG, NO_VIEW_CONFIG, PRESENT_CONFIG):
            row = tr.Readiness(319, NOW, **tr.inspect_config(config))
            self.assertFalse(row.executable)
            self.assertTrue(row.verification_pending)
            if row.draft:
                self.assertNotEqual(
                    row.draft, cp.TRAP_TARGET.commands("192.127.32.11", "u1")[0])
            else:
                self.assertIsNone(row.draft)

    def test_summary_never_says_ready(self):
        summary = tr.summarize([
            tr.Readiness(1, NOW, **tr.inspect_config(MAIN_CONFIG)),
            tr.Readiness(2, NOW, **tr.inspect_config(LEGACY_CONFIG)),
        ])
        self.assertTrue(summary["verification_pending"])
        self.assertEqual(summary["executable_drafts"], 0)
        self.assertEqual(summary["by_verdict"][tr.ONE_LINE_CANDIDATE], 2)
        self.assertEqual(summary["legacy_usm_syntax"], 1)
        self.assertEqual(summary["security_names"], {"u1": 1, "u2": 1})


class _DbCase(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        for table in (Switch.__table__, ConfigBackup.__table__):
            table.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def _switch(self, session, sid):
        row = Switch(id=sid, name=f"sw{sid}", ip_address=f"10.0.0.{sid}", is_active=True)
        session.add(row)
        session.flush()
        return row

    def _backup(self, session, sid, content, *, bid=None, minutes_ago=0):
        row = ConfigBackup(
            switch_id=sid, content=content, size_bytes=len(content),
            checksum=f"c{sid}-{bid}-{minutes_ago}",
            created_at=NOW - timedelta(minutes=minutes_ago))
        if bid is not None:
            row.id = bid
        session.add(row)
        session.flush()
        return row


class AuditAllTests(_DbCase):
    def test_classifies_three_shapes_and_a_missing_backup(self):
        with self.factory() as session:
            for sid in (1, 2, 3, 4):
                self._switch(session, sid)
            self._backup(session, 1, MAIN_CONFIG)
            self._backup(session, 2, LEGACY_CONFIG)
            self._backup(session, 3, NO_VIEW_CONFIG)
            session.commit()
            rows = {r.switch_id: r for r in tr.audit_all(session)}
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[1].verdict, tr.ONE_LINE_CANDIDATE)
        self.assertEqual(rows[2].verdict, tr.ONE_LINE_CANDIDATE)
        self.assertTrue(rows[2].legacy_usm_syntax)
        self.assertEqual(rows[2].security_name, "u2")
        self.assertEqual(rows[3].verdict, tr.NEEDS_VIEW_SETUP)
        self.assertEqual(rows[4].verdict, tr.NO_BACKUP)

    def test_latest_backup_uses_max_id_not_max_timestamp(self):
        """与 `engine_id.collect()` / `store_config_backup()` 同一口径。"""
        with self.factory() as session:
            self._switch(session, 1)
            self._backup(session, 1, PRESENT_CONFIG, bid=1, minutes_ago=0)
            self._backup(session, 1, MAIN_CONFIG, bid=2, minutes_ago=90)
            session.commit()
            row = tr.audit_all(session)[0]
        # id=2 的那份时间戳更早，但它才是「最新一份」。sqlite 会丢 tzinfo，两边都抹掉再比。
        self.assertEqual(row.verdict, tr.ONE_LINE_CANDIDATE)
        self.assertEqual(row.backup_at,
                         (NOW - timedelta(minutes=90)).replace(tzinfo=None))

    def test_audit_all_writes_nothing(self):
        """审计只读：跑完之后库里的行数一台、一份都没多。"""
        with self.factory() as session:
            self._switch(session, 1)
            self._backup(session, 1, MAIN_CONFIG)
            session.commit()
            tr.audit_all(session)
            self.assertEqual(session.query(ConfigBackup).count(), 1)
            self.assertEqual(session.query(Switch).count(), 1)


if __name__ == "__main__":
    unittest.main()
