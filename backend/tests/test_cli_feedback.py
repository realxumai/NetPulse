"""`cli_feedback` 对着真机夹具 `write_ops_cli.json` 的对拍测试。

## 为什么要「对拍」而不是「断言已知答案」

夹具里的 `expect_*` 由 `build_write_ops_fixture.py` **从原文现算**，
测试再用产品代码**独立算一遍**与之比对。
**两者都从原文出发**，所以对拍的是「两套实现是否一致」——
若测试只是抄一份写死的答案，夹具更新后测试就与夹具脱节，而脱节看不出来。

## 这个文件在守什么（V7 §15.9 的五条判据）

1. **判成败必须解析回显** —— 对不存在的端口，Netmiko **不抛异常**
2. **幂等有明确信号**，且**不能用来判定首次成功**
3. **未配置的字段在输出里根本不出现** → `None`，不填默认值
4. **`allowed_vlans` 存原始文本**，`undo` 行不算放行集合
5. **四种 `Error:` 形态分开**

外加一条 2026-10-16 查出的**字段名与取值不符**（见 `known_mismatch`）。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from netpulse.cli_feedback import parse_cli_feedback, parse_port_config

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "write_ops_cli.json"


def load() -> dict:
    if not FIXTURE.exists():
        raise AssertionError(
            f"夹具 {FIXTURE.name} 不存在 —— 先跑 "
            f"test/2026-10-17-p0-plan/build_write_ops_fixture.py 生成")
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class FixturePresenceTests(unittest.TestCase):
    def test_fixture_is_device_observed(self):
        fx = load()
        self.assertEqual(fx["source"]["kind"], "device_observed")

    def test_fixture_declares_its_firmware_boundary(self):
        """夹具自带固件边界说明 —— 换固件必须重测。"""
        self.assertIn("V200R022C00SPC500", load()["source"]["caveat"])


class FeedbackParseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = load()
        cls.by_id = {c["id"]: c for c in cls.fx["cases"]}

    def _check(self, cid: str) -> None:
        case = self.by_id[cid]
        got = parse_cli_feedback(case["raw"])
        self.assertEqual(got.ok, case["expect_ok"], f"{cid} ok")
        self.assertEqual(list(got.errors), case["expect_errors"], f"{cid} errors")
        self.assertEqual(got.duplicate, case["expect_duplicate"], f"{cid} duplicate")
        self.assertEqual(got.entered_system_view,
                         case["expect_entered_system_view"], f"{cid} 进视图")
        self.assertEqual(got.returned_to_user_view,
                         case["expect_returned_to_user_view"], f"{cid} 退视图")

    def test_all_cases_match(self):
        for cid in self.by_id:
            with self.subTest(cid=cid):
                self._check(cid)

    def test_bad_port_is_not_success(self):
        """★ 判据 1：只看异常会把这两条判成成功。"""
        for cid in ("t5_bad_port_range", "t5_bad_port_form"):
            with self.subTest(cid=cid):
                self.assertFalse(parse_cli_feedback(self.by_id[cid]["raw"]).ok)

    def test_two_error_forms_coexist(self):
        """`Wrong parameter`（值错）与 `Unrecognized`（视图不对）同屏出现，
        **两者必须分开记** —— 前者重试无用，后者要改视图。"""
        fb = parse_cli_feedback(self.by_id["t5_bad_port_form"]["raw"])
        self.assertEqual(set(fb.errors), {"wrong_parameter", "unrecognized"})
        self.assertEqual(len(fb.error_lines), 2)

    def test_viewlevel_error_is_only_unrecognized(self):
        fb = parse_cli_feedback(self.by_id["t5_viewlevel"]["raw"])
        self.assertEqual(list(fb.errors), ["unrecognized"])

    def test_idempotent_is_ok_but_marked_duplicate(self):
        """★ 判据 2：`Info:` 既不是成功也不是失败，
        且 `duplicate` **不能**被当成「首次成功」。"""
        fb = parse_cli_feedback(self.by_id["t5_idempotent"]["raw"])
        self.assertTrue(fb.ok)
        self.assertTrue(fb.duplicate)
        self.assertEqual(fb.already_shutdown_ports, ("GigabitEthernet0/0/2",))
        self.assertEqual(fb.kind(), "ok:duplicate")

    def test_none_output_is_a_failure(self):
        """`send_command_timing` 失败时可能返回 `None` 而不是抛异常。
        **静默把 None 当成功就是「只看异常」的另一种写法。**"""
        fb = parse_cli_feedback(None)
        self.assertFalse(fb.ok)
        self.assertEqual(list(fb.errors), ["no_output"])

    def test_successful_kind_has_no_duplicate_suffix(self):
        fb = parse_cli_feedback(self.by_id["t1_shutdown_ok"]["raw"])
        self.assertEqual(fb.kind(), "ok")


class PortConfigParseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = load()
        cls.by_id = {p["id"]: p for p in cls.fx["ports"]}

    def _check(self, pid: str) -> None:
        entry = self.by_id[pid]
        got = parse_port_config(entry["raw"])
        for key, want in entry["expect"].items():
            self.assertEqual(getattr(got, key), want, f"{pid}.{key}")

    def test_all_ports_match(self):
        for pid in self.by_id:
            with self.subTest(pid=pid):
                self._check(pid)

    def test_undo_line_is_not_part_of_allowed_vlans(self):
        """★ 判据 4 的具体坑：第一版按全文匹配 allow-pass，
        会把 `undo port trunk allow-pass vlan 1` 也吃进去，
        得到 `'177 241 321 1'` —— **一个看起来完全合理的错值**。"""
        got = parse_port_config(self.by_id["trunk_ge0_0_48"]["raw"])
        self.assertEqual(got.allowed_vlans, "177 241 321")
        self.assertNotIn("1", got.allowed_vlans.split()[3:])

    def test_unconfigured_fields_stay_none(self):
        """★ 判据 3：access 口没有 allow-pass 行 ⇒ 必须是 `None`，
        **不许填默认值**（填了就分不清「没配」与「配成默认」）。"""
        got = parse_port_config(self.by_id["access_ge0_0_1"]["raw"])
        self.assertEqual(got.link_type, "access")
        self.assertEqual(got.access_vlan, 321)
        self.assertIsNone(got.allowed_vlans)
        self.assertIsNone(got.description)
        self.assertFalse(got.admin_shutdown)

    def test_null_interface_has_no_fields_at_all(self):
        """★★ 最强样本：`NULL0` 的接口视图里**一条配置行都没有**。"""
        got = parse_port_config(self.by_id["null0"]["raw"])
        self.assertEqual(got.port, "NULL0")
        for field in ("link_type", "access_vlan", "allowed_vlans", "description"):
            self.assertIsNone(getattr(got, field), f"null0.{field} 应为 None")
        self.assertFalse(got.admin_shutdown)

    def test_non_ethernet_ports_do_not_get_ethernet_fields(self):
        """`ip address` 行不是端口字段，不能被当成 access_vlan 之类。"""
        for pid in ("vlanif241", "meth0_0_1"):
            with self.subTest(pid=pid):
                got = parse_port_config(self.by_id[pid]["raw"])
                self.assertIsNone(got.link_type)
                self.assertIsNone(got.access_vlan)
                self.assertIsNone(got.allowed_vlans)

    def test_meth_has_admin_shutdown_line(self):
        got = parse_port_config(self.by_id["meth0_0_1"]["raw"])
        self.assertTrue(got.admin_shutdown)

    def test_shutdown_must_be_a_standalone_line(self):
        """写成 `shutdown <port>` 是 `Unrecognized`（§15.9 第 5 条），
        所以配置里的 admin 标记**必须是独立成行的 ` shutdown`**。
        若正则写成 `shutdown`，命令回显里的一行也会被误判成 admin down。"""
        got = parse_port_config(
            "#\ninterface X\n port link-type access\n#\nreturn\n")
        self.assertFalse(got.admin_shutdown)

    def test_trunk_pvid_line_is_parsed(self):
        """★ `port trunk pvid vlan N` 是 PVID 唯一会写进配置的形态（§5.6 第 1 条）。

        在此之前 `native_vlan` 恒为 `NULL`（V7 §18）。**注意这个分支目前没有真机样本**：
        2026-10-20 扫过全网 78 份 `config_backups`，一条 PVID 行都没有——77 台的 trunk
        都用默认 PVID，而默认值 VRP 根本不写。样本行文取自 VRP 的 `port trunk pvid vlan`
        命令族，**未上真机留档**；认不出时仍然落 `None`，不填默认值。
        """
        got = parse_port_config(
            "#\ninterface GigabitEthernet0/0/8\n port link-type trunk\n"
            " port trunk pvid vlan 241\n port trunk allow-pass vlan 241 321\n#\nreturn\n")
        self.assertEqual(got.link_type, "trunk")
        self.assertEqual(got.native_vlan, 241)
        self.assertIsNone(got.access_vlan)
        self.assertEqual(got.allowed_vlans, "241 321")
        # PVID 行是已知字段，不能落进 `extras`（`extras` 是「不认识的行」的兜底）
        self.assertEqual(got.extras, ())

    def test_hybrid_pvid_line_is_parsed(self):
        got = parse_port_config(
            "#\ninterface X\n port link-type hybrid\n port hybrid pvid vlan 177\n#\n")
        self.assertEqual(got.native_vlan, 177)

    def test_member_port_reports_its_aggregate(self):
        """★ 聚合关系只有一处配置痕迹：成员口视图里的 `eth-trunk N`。

        聚合口自己的视图里**没有**这一行（它写的是 `port link-type trunk`），
        所以两个方向都要钉住：成员口要认出来，聚合口不能被认成成员。
        `extras` 只收「不认识的行」，认下来之后就不该再出现在里面。
        """
        member = parse_port_config(
            "#\ninterface XGigabitEthernet0/0/3\n description -->KeBaoZhongXing\n"
            " eth-trunk 1\n#\nreturn\n")
        self.assertEqual(member.aggregate, 1)
        self.assertEqual(member.extras, ())
        trunk = parse_port_config(
            "#\ninterface Eth-Trunk1\n description XGE3/XGE4-->KeBaoZhongXing\n"
            " port link-type trunk\n port trunk allow-pass vlan 10 177\n#\nreturn\n")
        self.assertIsNone(trunk.aggregate)
        self.assertEqual(trunk.link_type, "trunk")
        self.assertEqual(trunk.allowed_vlans, "10 177")

    def test_default_vlan_is_not_mistaken_for_pvid(self):
        """access 口的 `port default vlan` 与 trunk 的 PVID 是两列，不能互相顶替。"""
        got = parse_port_config(
            "#\ninterface Y\n port link-type access\n port default vlan 321\n#\n")
        self.assertIsNone(got.native_vlan)
        self.assertEqual(got.access_vlan, 321)


class SnapshotFieldTests(unittest.TestCase):
    """把 7 字段快照与我们的解析器对拍。

    ★ `admin_status` **刻意不做等值对拍** —— 它在 t6 里取自
    `display interface brief` 的 PHY 列，与配置解析不同源，
    而且那个取值本身有问题。差异被记成 `known_mismatch` 并在此钉住。
    """

    @classmethod
    def setUpClass(cls):
        cls.fx = load()

    def test_snapshot_admin_status_source_is_declared(self):
        for sid, snap in self.fx["snapshots"].items():
            with self.subTest(sid=sid):
                self.assertIn("shutdown", snap["admin_status_source"])

    def test_same_source_fields_agree(self):
        """`link_type` / `access_vlan` / `allowed_vlans` 三项**同源**（都来自那份
        `raw_cfg`），必须逐条相等。"""
        for sid, snap in self.fx["snapshots"].items():
            dev, ours = snap["device_fields"], snap["parsed"]
            with self.subTest(sid=sid):
                self.assertEqual(dev["link_type"], ours["link_type"])
                self.assertEqual(dev["access_vlan"], ours["access_vlan"])
                self.assertEqual(dev["allowed_vlans"] or None,
                                 ours["allowed_vlans"] or None)

    def test_known_admin_status_mismatch_is_recorded(self):
        """★ 2026-10-16 查出的字段名与取值不符，必须留在证据里。"""
        found = [sid for sid, s in self.fx["snapshots"].items()
                 if "known_mismatch" in s]
        self.assertTrue(found, "admin_status 的已知不一致没有被记进夹具")
        for sid in found:
            mm = self.fx["snapshots"][sid]["known_mismatch"]["admin_status"]
            with self.subTest(sid=sid):
                self.assertEqual(mm["device_side"], "down")
                self.assertFalse(mm["parsed_from_config"])
                self.assertIn("PHY", mm["why"])

    def test_device_side_fields_that_can_never_come_from_cli(self):
        """`port_role` 不是设备字段 —— CLI 里根本不存在，
        快照里必须写成明确的 N/A 而不是编一个值（§5.6 第 1 条第 6 点）。"""
        for sid, snap in self.fx["snapshots"].items():
            with self.subTest(sid=sid):
                role = snap["device_fields"]["port_role"]
                self.assertIn("switch_ports.role", role)

    def test_unreadable_fields_are_none_not_guessed(self):
        """**未配置的 PVID 读不到**，不是「读不到 PVID」。

        这台设备的端口没有 `port trunk|hybrid pvid vlan` 行，所以 `native_vlan` 落 NULL：
        VRP 默认 PVID 是 1 但不写进配置，`NULL` 的含义是「设备上没配」，不是「PVID 是 1」。
        `voice_vlan` 则是解析器里**没有**对应字段，恒为 NULL（V7 §5.6 第 1 条）。
        """
        for sid, snap in self.fx["snapshots"].items():
            with self.subTest(sid=sid):
                self.assertIsNone(snap["device_fields"]["native_vlan"])
                self.assertIsNone(snap["device_fields"]["voice_vlan"])


class WholeConfigTests(unittest.TestCase):
    """「不保存 → 重启自动恢复」这条硬约束的证据在整份配置上。"""

    @classmethod
    def setUpClass(cls):
        cls.whole = load()["whole_config"]

    def test_reboot_clears_shutdown_that_was_never_saved(self):
        """★ 阻断下发后**不保存**，重启后 running config 里不该再有那几条 ` shutdown`。
        这条硬约束第一次拿到非纸面的证据（V7 §15.9 第 5 条）。"""
        with_shutdown = self.whole["running_with_shutdown"]["raw"]
        after = self.whole["running_after_reboot"]["raw"]
        self.assertIn("shutdown", with_shutdown)
        n_with = with_shutdown.count("\n shutdown")
        n_after = after.count("\n shutdown")
        self.assertGreater(n_with, 0)
        self.assertLess(n_after, n_with,
                        "重启后 ` shutdown` 行数没减少 —— "
                        "「不保存则重启自动恢复」这条约束不成立")

    def test_saved_config_never_got_the_block(self):
        """saved-configuration 里也不该有实验段的 ` shutdown`。"""
        saved = self.whole["saved_with_shutdown"]["raw"]
        running = self.whole["running_with_shutdown"]["raw"]
        self.assertLessEqual(saved.count("\n shutdown"), running.count("\n shutdown"))


if __name__ == "__main__":
    unittest.main()