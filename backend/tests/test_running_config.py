"""running-config 分段、链路字段和角色建议。不连接交换机。"""

import unittest
from pathlib import Path

from netpulse.cli_feedback import parse_port_config
from netpulse.running_config import (
    block_for,
    config_problem,
    interface_blocks,
    name_keys,
    normalize_config,
    is_access_user_port,
    orient_from_roots,
    reverse_observations,
    port_fields_from_config,
    suggest_role,
    sysname_of,
)

ROOT = Path(__file__).resolve().parents[2]
SAVED = ROOT / "test" / "2026-10-17-port-ge09" / "dot26_running_config_1546.txt"


class RunningConfigTests(unittest.TestCase):
    def setUp(self):
        self.text = normalize_config(SAVED.read_text(encoding="utf-8"))

    def test_saved_dot26_keeps_trunks_and_leaves_blank_ports_empty(self):
        self.assertIsNone(config_problem(self.text))
        self.assertEqual(sysname_of(self.text), "241.26|4#3F_ICN")
        fields = port_fields_from_config(self.text)
        uplink = fields["GigabitEthernet0/0/8"]
        self.assertEqual(uplink["link_type"], "trunk")
        self.assertIsNone(uplink["access_vlan"])
        self.assertIn("to", uplink["allowed_vlans"])
        self.assertEqual(fields["GigabitEthernet0/0/52"]["link_type"], "trunk")
        access = fields["GigabitEthernet0/0/5"]
        self.assertEqual(access["link_type"], "access")
        self.assertEqual(access["access_vlan"], 321)
        blank = fields["GigabitEthernet0/0/17"]
        self.assertIsNone(blank["link_type"])
        self.assertIsNone(blank["access_vlan"])
        self.assertIsNone(blank["allowed_vlans"])

    def test_short_name_matches_one_block(self):
        blocks = interface_blocks(self.text)
        body = block_for("GE0/0/8", blocks)
        self.assertEqual(parse_port_config(body).link_type, "trunk")
        self.assertIn("GigabitEthernet0/0/8", name_keys("GE0/0/8"))

    def test_indented_v100_sysname_is_accepted(self):
        text = "\n".join([
            "#",
            "!Software Version V100R006C05",
            " sysname 241.21|4#1F_LT",
            "#",
            " interface GigabitEthernet0/0/1",
            " port link-type trunk",
            "#",
            "return",
        ])
        self.assertIsNone(config_problem(text))
        self.assertEqual(sysname_of(text), "241.21|4#1F_LT")
        fields = port_fields_from_config(text)
        self.assertEqual(fields["GigabitEthernet0/0/1"]["link_type"], "trunk")

    def test_paged_text_is_rejected(self):
        self.assertEqual(config_problem(self.text + "\n---- More ----"), "paged")

    def test_suggestion_needs_one_managed_neighbor(self):
        peer = [{"remote_sys_name": "core", "matched_switch_id": 9}]
        got = suggest_role("GE0/0/8", "trunk", 20, False, peer)
        self.assertIsNone(got["role"])
        self.assertEqual(got["reason"], "interswitch")
        self.assertEqual(got["peer"], "core")
        self.assertIsNone(suggest_role("GE0/0/1", "access", 1, False, peer))
        self.assertEqual(
            suggest_role("GE0/0/9", "trunk", 12, False, [])["reason"],
            "cascade",
        )
        self.assertIsNone(suggest_role("GE0/0/9", "trunk", 12, False, [])["role"])
        two = peer + [{"remote_sys_name": "other", "matched_switch_id": 10}]
        self.assertIsNone(suggest_role("GE0/0/8", "trunk", 1, False, two))

    def test_blank_link_type_with_many_macs_is_flagged(self):
        """没写 link-type 却学到大量 MAC 的口：前三条分支都不命中，会**完全隐形**。

        2797 `GigabitEthernet0/0/23` 就是这一类——`link_type` 空、`access_vlan` 空、
        345 个 MAC、LLDP 对端在册。成因通常是**老 trunk 口的配置被删掉了**（口回到
        出厂 hybrid，网线没人拔），或者一根误插 / 遗留的级联线。它既不是 trunk
        也不是 access，在建议列上一片空白，运维根本注意不到。

        **只给提示，不选边**（`role is None`）：朝上朝下要看拓扑和 LLDP，
        这里给不出结论，给一个「去查这根线」的动作就够了。
        """
        peer = [{"remote_sys_name": "17-2#_BZJ3", "matched_switch_id": 2797}]
        got = suggest_role("GigabitEthernet0/0/23", None, 345, False, peer)
        self.assertEqual(got["reason"], "noconfig")
        self.assertIsNone(got["role"])
        self.assertEqual(got["peer"], "17-2#_BZJ3")
        # 一对一：这条分支不该顶掉前面三条
        self.assertEqual(suggest_role("GE0/0/8", "trunk", 20, False, peer)["reason"], "interswitch")
        self.assertEqual(suggest_role("GE0/0/9", "trunk", 12, False, [])["reason"], "cascade")
        # 没邻居也照样提示，只是 peer 为空——「查到没有对端」本身也是结论
        self.assertEqual(suggest_role("GE0/0/23", None, 345, False, [])["reason"], "noconfig")
        self.assertIsNone(suggest_role("GE0/0/23", None, 345, False, [])["peer"])
        # 正常的裸 access 口（1 个 MAC）不许被误报
        self.assertIsNone(suggest_role("GE0/0/1", None, 1, False, []))
        self.assertIsNone(suggest_role("GE0/0/1", None, 5, False, []))
        # 写明了 access 的也不走这条（那是「配置在，人没标」，不是「配置没了」）
        self.assertIsNone(suggest_role("GE0/0/1", "access", 345, False, []))

    def test_access_and_blank_link_type_are_user_ports_except_meth(self):
        self.assertTrue(is_access_user_port("GigabitEthernet0/0/1", "access"))
        self.assertTrue(is_access_user_port("GE0/0/2", None))
        self.assertFalse(is_access_user_port("GigabitEthernet0/0/8", "trunk"))
        self.assertFalse(is_access_user_port("GigabitEthernet0/0/9", "hybrid"))
        self.assertFalse(is_access_user_port("MEth0/0/1", "access"))
        self.assertFalse(is_access_user_port("MEth0/0/1", None))
        self.assertFalse(is_access_user_port("Vlanif241", None))

    def test_remote_port_id_picks_xge_when_the_suffix_is_shared(self):
        ports = {
            12: [
                (5, "GigabitEthernet0/0/1"),
                (30, "XGigabitEthernet0/0/1"),
            ],
        }
        self.assertEqual(
            reverse_observations([(38, 12, "XGigabitEthernet0/0/1")], ports),
            [(12, 30, 38)],
        )
        self.assertEqual(
            reverse_observations([(38, 12, "XGE0/0/1")], ports),
            [(12, 30, 38)],
        )
        self.assertEqual(reverse_observations([(38, 12, "GE0/0/1")], ports), [(12, 5, 38)])
        both = {12: [(5, "GigabitEthernet0/0/1"), (6, "GigabitEthernet0/0/1")]}
        self.assertEqual(reverse_observations([(38, 12, "GE0/0/1")], both), [])

    def test_multiple_roots_orient_each_downstream_tree(self):
        # 两台顶层 1、2 之间没有 LLDP。3 挂在 1 下，4 挂在 2 下。
        oriented = orient_from_roots([
            (1, 10, 3),
            (3, 1, 1),
            (2, 10, 4),
            (4, 1, 2),
        ], {1, 2})
        self.assertEqual(oriented[(1, 10)], "downlink")
        self.assertEqual(oriented[(3, 1)], "uplink")
        self.assertEqual(oriented[(2, 10)], "downlink")
        self.assertEqual(oriented[(4, 1)], "uplink")
        # 两台顶层如果有一条 LLDP，距离都是 0，不标。
        self.assertEqual(orient_from_roots([(1, 9, 2), (2, 9, 1)], {1, 2}), {})
        # 同一层横联不标。3 与 4 距离都是 1。
        peer = orient_from_roots([
            (1, 10, 3), (3, 1, 1),
            (1, 11, 4), (4, 1, 1),
            (3, 2, 4), (4, 2, 3),
        ], {1})
        self.assertNotIn((3, 2), peer)
        self.assertNotIn((4, 2), peer)
        self.assertEqual(orient_from_roots([(1, 10, 3), (3, 1, 1)], set()), {})

    def test_meth_is_suggested_as_management_and_not_from_description(self):
        peer = [{"remote_sys_name": "core", "matched_switch_id": 9}]
        got = suggest_role("MEth0/0/1", "trunk", 3, False, peer)
        self.assertEqual(got["role"], "management")
        self.assertEqual(got["reason"], "meth")
        self.assertIsNone(suggest_role("GigabitEthernet0/0/1", "access", 0, False, []))


class ApplyLinkDmTests(unittest.TestCase):
    def test_invented_access_is_replaced_from_the_saved_config(self):
        import os
        from datetime import datetime

        from sqlalchemy import select
        from sqlalchemy.orm import Session

        try:
            from netpulse.db import make_engine
            from netpulse.dm_dialect import DMDialect  # noqa: F401
            from netpulse.models import Switch, SwitchPort
            from netpulse.services import apply_link_fields, store_config_backup
        except Exception as exc:
            self.skipTest(exc.__class__.__name__)
        password = os.environ.get("NETPULSE_PASSWORD")
        if not password:
            path = Path(__file__).resolve().parents[2] / "dm8" / "netpulse.pwd"
            if not path.is_file():
                self.skipTest("no dm password")
            password = path.read_text(encoding="utf-8").strip()
        text = SAVED.read_text(encoding="utf-8")
        engine = make_engine(password)
        now = datetime(2026, 10, 19, 10, 0, 0)
        with Session(engine) as session:
            try:
                switch = Switch(
                    name="replay-config",
                    ip_address="198.51.100.26",
                    vendor="huawei",
                    is_active=True,
                )
                session.add(switch)
                session.flush()
                session.add(SwitchPort(
                    switch_id=switch.id, port_ifindex=12, port_name="GigabitEthernet0/0/8",
                    role="unknown", link_type="access", access_vlan=1,
                ))
                session.add(SwitchPort(
                    switch_id=switch.id, port_ifindex=21, port_name="GigabitEthernet0/0/17",
                    role="unknown", link_type="access", access_vlan=1,
                ))
                session.flush()
                report = apply_link_fields(session, switch.id, text)
                ports = {
                    row.port_name: row
                    for row in session.scalars(select(SwitchPort).where(SwitchPort.switch_id == switch.id))
                }
                self.assertEqual(report["ports_updated"], 2)
                self.assertEqual(ports["GigabitEthernet0/0/8"].link_type, "trunk")
                self.assertIsNone(ports["GigabitEthernet0/0/8"].access_vlan)
                self.assertIsNone(ports["GigabitEthernet0/0/17"].link_type)
                self.assertIsNone(ports["GigabitEthernet0/0/17"].access_vlan)
                self.assertEqual(ports["GigabitEthernet0/0/8"].role, "unknown")
                first = store_config_backup(session, switch.id, text, now)
                second = store_config_backup(session, switch.id, text, now)
                self.assertTrue(first["stored"])
                self.assertFalse(second["stored"])
                self.assertEqual(first["id"], second["id"])
            finally:
                session.rollback()
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
