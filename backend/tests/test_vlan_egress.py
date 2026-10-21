"""§5.5 预检第 2 条：VLAN 出口位图的三态判据。全部离线。

位图样本不是编出来的，是 2026-10-20 现场抓的原文
（`test/2026-10-20-vlan-egress/`）。**用真样本才能测出偏移**——
自己拼一个「端口 1,2,3」的位图，两种偏移都能凑出想要的结果，测了等于没测。

这里刻意保留了 `dot1qVlanStaticUntaggedPorts` 的样本：它的偏移和 `…EgressPorts`
**不一样**（111 / 362 上都不同），而把两者的偏移当成同一个正是这次踩到的坑。
"""

import unittest
from datetime import datetime

from netpulse.trunk_path import uplink_plan, verdict_of_paths
from netpulse.vlan_egress import (
    EGRESS_OFFSET_BY_FIRMWARE,
    bit_positions,
    check_uplink_egress,
    parse_port_list,
    portlist_offset,
)

NOW = datetime(2026, 10, 20, 10, 0, 0)


class FakeValue:
    def __init__(self, octets):
        self._octets = octets

    def asOctets(self):
        return self._octets


class FakeGet:
    """按 `state` 造 `get_instance` 的返回，并记下被问到的 OID。

    `by_oid` 用来让不同实例给不同回答（`egress` 与 `name` 各一条）。
    """

    def __init__(self, state="value", octets=b"", error=None, by_oid=None):
        self.state = state
        self.octets = octets
        self.error = error
        self.by_oid = by_oid or {}
        self.oids = []
        self.kwargs = []

    async def __call__(self, credentials, userdata, oid, **kwargs):
        self.oids.append(oid)
        self.kwargs.append(dict(kwargs))
        if oid in self.by_oid:
            return self.by_oid[oid]
        if self.state == "value":
            return {"state": "value", "value": FakeValue(self.octets), "error": None}
        return {"state": self.state, "value": None, "error": self.error or self.state}


class FakeWalk:
    def __init__(self, rows, completed=True, error=None):
        self.rows = rows
        self.completed = completed
        self.error = error
        self.calls = 0

    async def __call__(self, credentials, userdata, base, **kwargs):
        self.calls += 1
        return self.rows, {
            "completed": self.completed,
            "stop_reason": "end_of_column" if self.completed else "error",
            "error": self.error,
        }


def bridge_rows():
    # 桥端口 → ifIndex：3:7、5:9、6:10
    return [
        ("1.3.6.1.2.1.17.1.4.1.2.3", 7),
        ("1.3.6.1.2.1.17.1.4.1.2.5", 9),
        ("1.3.6.1.2.1.17.1.4.1.2.6", 10),
    ]


def bits_for(ports, length=8):
    octets = bytearray(length)
    for port in ports:
        index, bit = divmod(port, 8)
        if index >= len(octets):
            octets.extend(b"\x00" * (index + 1 - len(octets)))
        octets[index] |= 0x80 >> bit
    return bytes(octets)


class ParseTests(unittest.TestCase):
    def test_egress_sample_on_old_firmware_is_rfc(self):
        # 111 / VLAN 93 的 egress 原文前 7 个八位组。设备 `display vlan 93` 给的是
        # UT:{13,14,15,16} TG:{8,52}；偏移 1 恰好把 8 和 52 解出来，偏移 0 两个都没有。
        octets = bytes.fromhex("010ffffffffef0") + b"\x00" * 79
        ports = parse_port_list(octets, offset=1)
        self.assertIn(8, ports)
        self.assertIn(52, ports)
        self.assertTrue({13, 14, 15, 16} <= ports)
        self.assertNotIn(8, parse_port_list(octets, offset=0))
        self.assertNotIn(52, parse_port_list(octets, offset=0))

    def test_untagged_sample_needs_a_different_offset_than_egress(self):
        # 同一台 111、同一个 VLAN 93 的 untagged 原文 `000780000000000000`：
        # 设备说是 {13,14,15,16} → 偏移 0。**与 egress 的偏移 1 不同。**
        octets = bytes.fromhex("000780000000000000")
        self.assertEqual(parse_port_list(octets, offset=0), {13, 14, 15, 16})
        self.assertEqual(parse_port_list(octets, offset=1), {14, 15, 16, 17})

    def test_new_firmware_untagged_sample_is_rfc(self):
        # 362 / V200R021C00SPC100 / VLAN 7 的 untagged 原文前 6 个八位组
        octets = bytes.fromhex("ffffffff8ffc") + b"\x00" * 103
        ports = parse_port_list(octets, offset=1)
        expected = set(range(1, 34)) | set(range(37, 47))
        self.assertEqual(ports, expected)
        self.assertEqual(parse_port_list(octets, offset=0),
                         {port - 1 for port in expected})

    def test_v100r006_current_egress_is_offset_zero(self):
        # 319 / V100R006C05 / VLAN 1 的 `dot1qVlanCurrentEgressPorts`
        octets = bytes.fromhex("000060000000000000")
        self.assertEqual(parse_port_list(octets, offset=0), {17, 18})
        self.assertEqual(parse_port_list(octets, offset=1), {18, 19})

    def test_empty_bitmap_is_an_empty_set(self):
        self.assertEqual(parse_port_list(b"", offset=0), set())
        self.assertEqual(parse_port_list(b"\x00" * 9, offset=1), set())

    def test_offset_has_no_default_and_rejects_junk(self):
        with self.assertRaises(ValueError):
            parse_port_list(b"\x80", offset=2)

    def test_firmware_table_holds_the_measured_egress_offsets(self):
        self.assertEqual(portlist_offset("V100R006C05"), 0)
        for firmware in ("V200R008C00SPC500", "V200R010C00SPC600",
                         "V200R011C10SPC600", "V200R019C00SPC500",
                         "V200R019C10SPC500", "V200R020C10SPC500",
                         "V200R021C00SPC100", "V200R021C01SPC200",
                         "V200R021C10SPC600", "V200R022C00SPC500",
                         "V600R023C00SPC500"):
            self.assertEqual(portlist_offset(firmware), 1, firmware)
        # 前缀相同、版本不同：**不得**借用邻居的结论
        self.assertIsNone(portlist_offset("V200R010C00SPC700"))
        self.assertIsNone(portlist_offset("V200R012C00SPC500"))
        self.assertIsNone(portlist_offset("V600R022C00SPC500"))
        self.assertIsNone(portlist_offset(None))
        self.assertIsNone(portlist_offset(""))
        self.assertEqual(set(EGRESS_OFFSET_BY_FIRMWARE.values()), {0, 1})


class EgressTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, *, firmware="V200R022C00SPC500", port_ifindex=9,
                   port_link_type="trunk", state="value", octets=None, walk=None):
        get = FakeGet(state=state, octets=octets if octets is not None else b"")
        verdict = await check_uplink_egress(
            {"ip_address": "192.0.2.1"}, object(),
            firmware=firmware, vlan_id=190, port_ifindex=port_ifindex,
            port_link_type=port_link_type,
            get=get, walk=walk or FakeWalk(bridge_rows()))
        return verdict, get

    async def test_walk_only_kwargs_are_not_forwarded_to_get(self):
        # `method` 只有 `walk_column` 认；原样喂给 `get_instance` 是运行期 `TypeError`
        get = FakeGet(octets=bits_for({4, 5}))
        verdict = await check_uplink_egress(
            {"ip_address": "192.0.2.1"}, object(),
            firmware="V200R022C00SPC500", vlan_id=190, port_ifindex=9,
            port_link_type="trunk", get=get, walk=FakeWalk(bridge_rows()),
            method="next", snmp_timeout=8.0, snmp_retries=1)
        self.assertEqual(verdict["status"], "pass")
        for kwargs in get.kwargs:
            self.assertNotIn("method", kwargs)
            self.assertEqual(kwargs.get("snmp_timeout"), 8.0)

    async def test_uplink_in_egress_passes(self):
        # 偏移 1：桥端口 5 落在第 4 位
        verdict, get = await self._run(octets=bits_for({4, 5}))
        self.assertEqual(verdict["status"], "pass")
        self.assertEqual(verdict["bridge_port"], 5)
        self.assertEqual(verdict["offset"], 1)
        self.assertEqual(get.oids, ["1.3.6.1.2.1.17.7.1.4.3.1.2.190"])

    async def test_uplink_missing_from_egress_fails(self):
        verdict, _ = await self._run(octets=bits_for({3, 6}))
        self.assertEqual(verdict["status"], "fail")
        self.assertEqual(verdict["reason"], "uplink_not_in_egress")

    async def test_all_zero_bitmap_fails(self):
        verdict, _ = await self._run(octets=b"\x00" * 9)
        self.assertEqual(verdict["status"], "fail")

    async def test_old_firmware_uses_offset_zero(self):
        # V100R006C05：桥端口 5 落在第 5 位；按偏移 1 会错读成端口 6
        verdict, _ = await self._run(firmware="V100R006C05", octets=bits_for({5}))
        self.assertEqual(verdict["status"], "pass")
        self.assertEqual(verdict["offset"], 0)
        verdict, _ = await self._run(firmware="V100R006C05", octets=bits_for({4}))
        self.assertEqual(verdict["status"], "fail")

    async def test_unconfigured_port_is_unknown(self):
        # 没配过 VLAN 的口会出现在每个 VLAN 的 egress 里，不能拿它问
        for link_type in (None, "access", "hybrid"):
            verdict, get = await self._run(port_link_type=link_type,
                                           octets=bits_for({4, 5}))
            self.assertEqual(verdict["status"], "unknown")
            self.assertEqual(verdict["reason"], "port_not_trunk")
            self.assertEqual(get.oids, [])

    async def test_unmeasured_firmware_is_unknown_and_touches_nothing(self):
        get = FakeGet(state="value", octets=bits_for({4, 5}))
        walk = FakeWalk(bridge_rows())
        verdict = await check_uplink_egress(
            {"ip_address": "192.0.2.1"}, object(),
            firmware="V200R999C00SPC500", vlan_id=190, port_ifindex=9,
            port_link_type="trunk", get=get, walk=walk)
        self.assertEqual(verdict["status"], "unknown")
        self.assertEqual(verdict["reason"], "firmware_unmeasured")
        self.assertEqual(get.oids, [])
        self.assertEqual(walk.calls, 0)

    async def test_incomplete_bridge_table_is_unknown(self):
        verdict, get = await self._run(
            octets=bits_for({4, 5}),
            walk=FakeWalk(bridge_rows(), completed=False, error="timeout"))
        self.assertEqual(verdict["status"], "unknown")
        self.assertEqual(verdict["reason"], "bridge_table_incomplete")
        self.assertEqual(get.oids, [])

    async def test_port_missing_from_bridge_table_is_unknown(self):
        verdict, _ = await self._run(port_ifindex=99, octets=bits_for({4, 5}))
        self.assertEqual(verdict["status"], "unknown")
        self.assertEqual(verdict["reason"], "port_not_bridge")

    async def test_timeout_is_unknown_not_fail(self):
        verdict, _ = await self._run(state="timeout")
        self.assertEqual(verdict["status"], "unknown")
        self.assertEqual(verdict["reason"], "egress_timeout")

    async def test_device_error_is_unknown(self):
        verdict, _ = await self._run(state="error")
        self.assertEqual(verdict["status"], "unknown")
        self.assertEqual(verdict["reason"], "egress_error")

    async def test_absent_egress_with_existing_vlan_is_unknown(self):
        # 2825 / V200R022 上见过：VLAN 192 有 egress，178 整条 noSuchInstance。
        # name 有值（哪怕是空串）说明 VLAN 在，是 egress 这一叶没实现 → 不能判 fail
        get = FakeGet(by_oid={
            "1.3.6.1.2.1.17.7.1.4.3.1.2.190":
                {"state": "absent", "value": None, "error": "NoSuchInstance"},
            "1.3.6.1.2.1.17.7.1.4.3.1.1.190":
                {"state": "value", "value": FakeValue(b""), "error": None},
        })
        verdict = await check_uplink_egress(
            {"ip_address": "192.0.2.1"}, object(),
            firmware="V200R022C00SPC500", vlan_id=190, port_ifindex=9,
            port_link_type="trunk", get=get, walk=FakeWalk(bridge_rows()))
        self.assertEqual(verdict["status"], "unknown")
        self.assertEqual(verdict["reason"], "egress_absent")
        self.assertEqual(get.oids[-1], "1.3.6.1.2.1.17.7.1.4.3.1.1.190")

    async def test_absent_vlan_is_fail(self):
        # egress 与 name 都 noSuchInstance：这台没有这个 VLAN（实测 2825 VLAN 178）
        get = FakeGet(state="absent")
        verdict = await check_uplink_egress(
            {"ip_address": "192.0.2.1"}, object(),
            firmware="V200R022C00SPC500", vlan_id=178, port_ifindex=9,
            port_link_type="trunk", get=get, walk=FakeWalk(bridge_rows()))
        self.assertEqual(verdict["status"], "fail")
        self.assertEqual(verdict["reason"], "vlan_absent")

    async def test_absent_egress_but_name_timeout_is_unknown(self):
        get = FakeGet(by_oid={
            "1.3.6.1.2.1.17.7.1.4.3.1.2.190":
                {"state": "absent", "value": None, "error": "NoSuchInstance"},
            "1.3.6.1.2.1.17.7.1.4.3.1.1.190":
                {"state": "timeout", "value": None, "error": "8s"},
        })
        verdict = await check_uplink_egress(
            {"ip_address": "192.0.2.1"}, object(),
            firmware="V200R022C00SPC500", vlan_id=190, port_ifindex=9,
            port_link_type="trunk", get=get, walk=FakeWalk(bridge_rows()))
        self.assertEqual(verdict["status"], "unknown")
        self.assertEqual(verdict["reason"], "name_timeout")

    async def test_non_octet_value_is_unknown(self):
        class NotOctets:
            pass

        async def get(credentials, userdata, oid, **kwargs):
            return {"state": "value", "value": NotOctets(), "error": None}

        verdict = await check_uplink_egress(
            {"ip_address": "192.0.2.1"}, object(),
            firmware="V200R022C00SPC500", vlan_id=190, port_ifindex=9,
            port_link_type="trunk", get=get, walk=FakeWalk(bridge_rows()))
        self.assertEqual(verdict["status"], "unknown")
        self.assertEqual(verdict["reason"], "egress_not_octets")


class PathTests(unittest.TestCase):
    def test_default_still_returns_unsampled(self):
        edges = [(1, 2, NOW), (2, 3, NOW)]
        plan = uplink_plan(edges, 1, {1, 3}, now=NOW)
        self.assertEqual(plan["precheck"], "unknown")
        self.assertEqual(plan["reason"], "egress_unsampled")

    def test_all_edges_pass(self):
        edges = [(1, 2, NOW), (2, 3, NOW)]
        plan = uplink_plan(edges, 1, {1, 3}, now=NOW,
                           edge_verdicts={(1, 2): "pass", (2, 3): "pass"})
        self.assertEqual(plan["precheck"], "pass")
        self.assertEqual(plan["paths"], [[1, 2, 3]])

    def test_one_failing_edge_fails_the_whole_precheck(self):
        edges = [(1, 2, NOW), (2, 3, NOW)]
        plan = uplink_plan(edges, 1, {1, 3}, now=NOW,
                           edge_verdicts={(1, 2): "pass", (2, 3): "fail"})
        self.assertEqual(plan["precheck"], "fail")
        self.assertEqual(plan["edge"], [2, 3])

    def test_unread_edge_is_unknown_not_pass(self):
        edges = [(1, 2, NOW), (2, 3, NOW)]
        plan = uplink_plan(edges, 1, {1, 3}, now=NOW,
                           edge_verdicts={(1, 2): "pass", (2, 3): "unknown"})
        self.assertEqual(plan["precheck"], "unknown")
        self.assertEqual(plan["reason"], "edge_unread")

    def test_missing_edge_entry_defaults_to_unknown(self):
        plan = verdict_of_paths([[1, 2, 3]], {(1, 2): "pass"})
        self.assertEqual(plan["precheck"], "unknown")

    def test_both_equal_length_paths_must_pass(self):
        # 1-2-4 与 1-3-4 等长：只放行一条不算过
        paths = [[1, 2, 4], [1, 3, 4]]
        self.assertEqual(
            verdict_of_paths(paths, {(1, 2): "pass", (2, 4): "pass",
                                     (1, 3): "pass", (3, 4): "fail"})["precheck"],
            "fail")
        self.assertEqual(
            verdict_of_paths(paths, {(1, 2): "pass", (2, 4): "pass",
                                     (1, 3): "pass", (3, 4): "unknown"})["precheck"],
            "unknown")
        self.assertEqual(
            verdict_of_paths(paths, {(1, 2): "pass", (2, 4): "pass",
                                     (1, 3): "pass", (3, 4): "pass"})["precheck"],
            "pass")

    def test_local_only_never_reads_egress(self):
        plan = uplink_plan([], 1, {1}, now=NOW, edge_verdicts={})
        self.assertEqual(plan["precheck"], "pass")
        self.assertEqual(plan["reason"], "local_only")


if __name__ == "__main__":
    unittest.main()
