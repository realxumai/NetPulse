"""本波接线：注入 walk、只告警、过门槛 CLI、读列与容量。不开 UDP，不开 SSH。"""

import asyncio
import json
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from netpulse.cli_mac import CLI_GATE_FIRMWARES, parse_cli_mac
from netpulse.collect_columns import (
    SIDE_COLUMNS,
    ColumnIncomplete,
    encode_varbind,
    parse_arp,
    parse_bridge_ifindex,
    parse_entity_serial,
    parse_if_table,
    parse_lldp,
    parse_pvid,
    parse_vlan_names,
    side_column_walker,
    walk_side_columns,
)
from netpulse.collect_store import PortView, persist_decision_events
from netpulse.checks import (
    DOT1Q_PVID, IF_ADMIN_STATUS, IF_DESCR, IF_NAME, IF_OPER_STATUS,
)
from netpulse.collect_worker import (
    CollectRuntime,
    apply_side_columns,
    assemble_round,
    fetch_switch,
    tiers_for_switch,
)
from netpulse.models import DetectionEvent
from netpulse.settlement import Sighting
from netpulse.snmp_source import (
    BRIDGE_BASE_PORT_IFINDEX,
    CollectionFailed,
    CollectionNotReady,
    MacSource,
)
from netpulse.wizard import capacity_advice

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "test" / "2026-10-16-p0-raw-varbinds" / "raw"
CLI = ROOT / "test" / "2026-10-15-cli-per-firmware" / "raw" / "362-192.127.8.10.txt"
V600 = ROOT / "test" / "2026-10-13-measure-plan" / "fdb_raw_display_v600_407.txt"
NOW = datetime(2026, 10, 17, 8, 0, 0)


def _switch(**kwargs):
    base = dict(id=7, mac_source="snmp", firmware_version="V200R021C00SPC100",
                ip_address="198.51.100.7", snmp_version="v2c")
    base.update(kwargs)
    return SimpleNamespace(**base)


def _policy(action="isolate_vlan"):
    return SimpleNamespace(id=1, scope_type="global", switch_id=None,
                           port_ifindex=None, action=action, enabled=True)


class TickRoundTests(unittest.TestCase):
    def test_empty_targets_are_not_a_failure(self):
        result = assemble_round(
            [], ports=[], ledger=[], authorized=set(), fetch=lambda _s: [],
            runtime=CollectRuntime(), now=NOW,
        )
        self.assertEqual(result["reason"], "no_switches")
        self.assertFalse(result["dispatched"])

    def test_busy_gate_does_not_fetch(self):
        runtime = CollectRuntime()
        from netpulse.collect_round import start_round

        start_round(runtime.gate, "old", {7})
        calls = []
        result = assemble_round(
            [_switch()], ports=[], ledger=[], authorized=set(),
            fetch=lambda switch: calls.append(switch.id),
            runtime=runtime, now=NOW,
        )
        self.assertEqual(result["reason"], "round_busy")
        self.assertEqual(calls, [])

    def test_a_disabled_action_is_judged_and_not_sent(self):
        """* isolate_vlan 已于 2026-10-21 退场（V7 §5.2）。

        退场前：固件未实测 → 降级 shutdown 并留痕（enforce_held）。
        **现在：停用的动作一条命令都不发**，判定层直接跳过并留痕
        （ction_disabled）——不静默降级成断链路。
        """
        mac = "00:16:31:d9:64:ee"
        ports = [PortView(7, 6, "GE0/0/6", "user")]

        def fetch(_switch):
            return [Sighting(7, 6, "GE0/0/6", "user", mac)]

        result = assemble_round(
            [_switch()], ports=ports, ledger=[], authorized=set(), fetch=fetch,
            runtime=CollectRuntime(), now=NOW, policies=[_policy()],
            firmware_by_switch={7: "V200R019C00SPC500"},
        )
        self.assertEqual(result["reason"], "dispatched")
        self.assertEqual(len(result["events"]), 1)
        event = result["events"][0]
        self.assertEqual(event["event_type"], "isolate_vlan_missing")
        self.assertIn("目标 VLAN", event["detail"])
        self.assertEqual(result["plan"].enqueue, [])

    def test_five_failures_still_get_a_sixth_attempt(self):
        """§10.1（2026-10-29）：自动熔断已撤销。**连败多少轮，下一轮照样试探。**

        旧判据「第 5 次失败后不再取数」会让关机 16 小时的班次设备在恢复后
        第一轮采不到，本测试守它的反面：计数涨到 5、10 都不影响下一轮投递。
        """
        runtime = CollectRuntime()
        calls = []

        def fetch(_switch):
            calls.append(1)
            raise CollectionFailed("timeout", "COLLECT_TIMEOUT_SEC")

        ports = [PortView(7, 1, "GE0/0/1", "user")]
        for _ in range(5):
            assemble_round(
                [_switch()], ports=ports, ledger=[], authorized=set(),
                fetch=fetch, runtime=runtime, now=NOW,
            )
        self.assertEqual(runtime.fail_counts[7], 5)
        calls.clear()
        result = assemble_round(
            [_switch()], ports=ports, ledger=[], authorized=set(),
            fetch=fetch, runtime=runtime, now=NOW,
        )
        self.assertEqual(result["outcome"].terminals[7], "timeout",
                         "第 6 轮照样真的取数，不得被任何跨轮状态跳过")
        self.assertEqual(calls, [1])
        self.assertEqual(runtime.fail_counts[7], 6)

    def test_drop_does_not_count_as_a_failure(self):
        runtime = CollectRuntime()
        from netpulse.collect_round import FetchNotReady

        def fetch(_switch):
            raise FetchNotReady("mac_source=unknown")

        assemble_round(
            [_switch(mac_source="unknown")], ports=[], ledger=[], authorized=set(),
            fetch=fetch, runtime=runtime, now=NOW,
        )
        self.assertEqual(runtime.fail_counts[7], 0)

    def test_decision_rows_are_events_only(self):
        class Bag:
            def __init__(self):
                self.added = []

            def add(self, obj):
                self.added.append(obj)

            def flush(self):
                return None

        bag = Bag()
        persist_decision_events(bag, [{
            "event_type": "enforce_held",
            "mac": "00:16:31:d9:64:ee",
            "switch_id": 7,
            "port_ifindex": 6,
            "port_name": "GE0/0/6",
            "port_role": "user",
            "detail": "已判定、未投递",
        }], now=NOW)
        self.assertEqual(len(bag.added), 1)
        self.assertIsInstance(bag.added[0], DetectionEvent)
        self.assertEqual(bag.added[0].__tablename__, "detection_events")


class FetchTests(unittest.TestCase):
    def test_gated_cli_text_becomes_sightings(self):
        text = CLI.read_text(encoding="utf-8")
        parsed = parse_cli_mac(text, "V200R021C00SPC100")
        self.assertEqual(len(parsed), 8)
        self.assertEqual(parsed[0]["mac"], "00:16:31:d9:64:ee")
        views = [PortView(362, 6, "GE0/0/6", "user")]
        from netpulse.collect_worker import MemoryHostLock

        rows = fetch_switch(
            _switch(id=362, mac_source="cli", firmware_version="V200R021C00SPC100"),
            source=MacSource(), credentials={}, walk_fn=None, port_views=views,
            lock=MemoryHostLock(), timeout_sec=1, cli_text=text,
        )
        self.assertEqual(rows[0].port_ifindex, 6)
        self.assertEqual(rows[0].mac, "00:16:31:d9:64:ee")

    def test_cli_short_names_match_full_ifname_ports(self):
        """CLI 的短名 `GE0/0/6` 必须认得出库里 `ifName` 全名那一行。

        **回归用例（2026-10-29 真机）**：2825 上 `display mac-address` 打的是
        `GE0/0/25`，`switch_ports.port_name` 是 `GigabitEthernet0/0/25`。
        旧实现只做精确匹配 → 62 行全部落空 → 本轮仍记 `success`、0 条 sightings，
        等于把 62 条在线终端判成离线。测试夹具以前把 `port_name` 直接写成短名，
        所以这条路径一直没被覆盖到。
        """
        text = CLI.read_text(encoding="utf-8")
        short_ports = (6, 10, 1, 4, 8, 2, 12, 47)
        views = [PortView(362, ifindex, f"GigabitEthernet0/0/{ifindex}", "user")
                 for ifindex in short_ports]
        from netpulse.collect_worker import MemoryHostLock

        rows = fetch_switch(
            _switch(id=362, mac_source="cli", firmware_version="V200R021C00SPC100"),
            source=MacSource(), credentials={}, walk_fn=None, port_views=views,
            lock=MemoryHostLock(), timeout_sec=1, cli_text=text,
        )
        self.assertEqual(len(rows), 8)
        self.assertEqual({row.port_ifindex for row in rows}, set(short_ports))
        self.assertEqual(rows[0].port_name, "GigabitEthernet0/0/6")

    def test_cli_names_that_match_nothing_fail_the_round(self):
        """一个端口名都对不上时**不能当成功空表**：抛 `CollectionFailed`。

        成功空表会推进 `miss_rounds`——把「我们没认出来」伪装成「设备上没有」。
        """
        text = CLI.read_text(encoding="utf-8")
        from netpulse.collect_worker import MemoryHostLock
        from netpulse.snmp_source import CollectionFailed

        with self.assertRaises(CollectionFailed) as ctx:
            fetch_switch(
                _switch(id=362, mac_source="cli", firmware_version="V200R021C00SPC100"),
                source=MacSource(), credentials={}, walk_fn=None,
                port_views=[PortView(362, 99, "GigabitEthernet0/0/99", "user")],
                lock=MemoryHostLock(), timeout_sec=1, cli_text=text,
            )
        self.assertEqual(ctx.exception.reason, "cli_port_names")

    def test_cli_without_text_does_not_open_ssh(self):
        from netpulse.collect_round import FetchNotReady
        from netpulse.collect_worker import MemoryHostLock

        with self.assertRaises(FetchNotReady) as ctx:
            fetch_switch(
                _switch(mac_source="cli"),
                source=MacSource(), credentials={}, walk_fn=None, port_views=[],
                lock=MemoryHostLock(), timeout_sec=1, cli_text=None,
            )
        self.assertIn("本波不开 SSH", str(ctx.exception))

    def test_v600_cli_stays_closed(self):
        text = V600.read_text(encoding="utf-8")
        with self.assertRaises(CollectionNotReady) as ctx:
            parse_cli_mac(text, "V600R023C00SPC500")
        self.assertIn("V600R023C00SPC500", str(ctx.exception))
        self.assertEqual(len(CLI_GATE_FIRMWARES), 11)
        self.assertNotIn("V600R023C00SPC500", CLI_GATE_FIRMWARES)

    def test_gate_failure_stops_the_walk_before_any_column(self):
        """门控不通过 → `CollectionFailed(unreachable)`，**一列都不走**（§10.1）。"""
        from netpulse.collect_worker import MemoryHostLock
        from netpulse.status_probe import GateResult

        walked = []

        async def _walk(*_args, **_kwargs):
            walked.append(1)
            return [], {"completed": True, "stop_reason": "end_of_column"}

        with self.assertRaises(CollectionFailed) as ctx:
            fetch_switch(
                _switch(),
                source=MacSource(),
                credentials={"ip_address": "198.51.100.7", "snmp_version": "v2c", "community": "fixture"},
                walk_fn=_walk, port_views=[], lock=MemoryHostLock(), timeout_sec=5,
                gate_fn=lambda cred, icmp=None: GateResult(
                    "unreachable", False, None, False, None,
                    "icmp_failed: exit=1", "unreachable"),
            )
        self.assertEqual(ctx.exception.reason, "unreachable")
        self.assertEqual(walked, [], "门控不通过还 walk 了")

    def test_gate_pass_then_collection_proceeds(self):
        """门控通过 → 照常取数，`on_gate` 收到的是**通过**的结果。

        取数走 CLI 原文（与 `test_gated_cli_text_becomes_sightings` 同一条路）：
        SNMP 假 walk 的 0 行会触发「阶梯全空」失败，那与本测试要验的
        「门控之后流程没变」无关。
        """
        from netpulse.collect_worker import MemoryHostLock
        from netpulse.status_probe import GateResult

        reported = []
        views = [PortView(362, 6, "GE0/0/6", "user")]
        rows = fetch_switch(
            _switch(id=362, mac_source="cli", firmware_version="V200R021C00SPC100"),
            source=MacSource(), credentials={}, walk_fn=None, port_views=views,
            lock=MemoryHostLock(), timeout_sec=1,
            cli_text=CLI.read_text(encoding="utf-8"),
            gate_fn=lambda cred, icmp=None: GateResult(
                "online", None, None, True, 86400, None, None),
            on_gate=lambda switch_id, result: reported.append((switch_id, result)),
        )
        self.assertEqual(rows[0].port_ifindex, 6)
        self.assertEqual(len(reported), 1)
        self.assertTrue(reported[0][1].passed)
        self.assertEqual(reported[0][1].state, "online")

    def test_short_timeout_does_not_wait_out_the_minute(self):
        from netpulse.collect_worker import MemoryHostLock

        async def slow(*_args, **_kwargs):
            await asyncio.sleep(1)
            return [], {"completed": True, "stop_reason": "end_of_column", "seconds": 1}

        with self.assertRaises(CollectionFailed) as ctx:
            fetch_switch(
                _switch(),
                source=MacSource(),
                credentials={"ip_address": "198.51.100.7", "snmp_version": "v2c", "community": "fixture"},
                walk_fn=slow, port_views=[], lock=MemoryHostLock(), timeout_sec=0.05,
            )
        self.assertEqual(ctx.exception.reason, "timeout")


class ColumnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(RAW / "20261016-090617-822.json", encoding="utf-8") as handle:
            cls.small = json.load(handle)["columns"]
        with open(RAW / "20261016-090617-111.json", encoding="utf-8") as handle:
            cls.wide = json.load(handle)["columns"]

    def test_interface_and_lldp_from_822(self):
        self.assertFalse(self.small["if_alias"]["completed"])
        ports = parse_if_table(self.small)
        self.assertGreater(len(ports), 0)
        named = [row for row in ports if row["description"] and row["description"] == row["port_name"]]
        self.assertEqual(named, [])
        self.assertTrue(all(row["admin_status"] in ("up", "down", "testing") for row in ports))
        neighbors = parse_lldp(self.small)
        self.assertGreater(len(neighbors), 0)
        mapped = [row for row in neighbors if row["local_port_ifindex"] is not None]
        self.assertGreater(len(mapped), 0)
        if_indexes = {row["port_ifindex"] for row in ports}
        self.assertTrue(all(row["local_port_ifindex"] in if_indexes for row in mapped))

    def test_empty_vlan_names_on_111_stay(self):
        names = parse_vlan_names(self.wide)
        self.assertGreater(len(names), 4000)
        self.assertTrue(any(row["name"] == "" for row in names))

    def test_111_lldp_uses_unique_interface_suffix_when_loc_port_id_is_empty(self):
        """111 的 lldpLocPortId 是 0 行。邻居索引末段 8 / 52 对上 GE0/0/8 与 GE0/0/52。"""
        neighbors = parse_lldp(self.wide)
        by_name = {row["remote_sys_name"]: row["local_port_ifindex"] for row in neighbors}
        ports = {row["port_name"]: row["port_ifindex"] for row in parse_if_table(self.wide)}
        self.assertEqual(by_name.get("test"), ports["GigabitEthernet0/0/8"])
        self.assertEqual(by_name.get("241.254|10-1#HJ"), ports["GigabitEthernet0/0/52"])

    def test_pvid_without_bridge_map_does_not_invent_ifindex(self):
        rows = parse_pvid(self.small, None)
        self.assertGreater(len(rows), 0)
        self.assertTrue(all(row["port_ifindex"] is None for row in rows))

    def test_incomplete_column_is_not_a_table(self):
        broken = {"if_name": {"completed": False, "stop_reason": "timeout", "values": []}}
        with self.assertRaises(ColumnIncomplete):
            parse_if_table(broken)


class EntitySerialTests(unittest.TestCase):
    """ENTITY-MIB chassis 行判据（2026-10-21 真机 111 / 2815 / 407 实测的三种形态）。

    blob 的形态与 `_walk_side` / `mac_probe._read_serial` 落盘的一致：
    `{"oid_base", "completed", "values": [{"oid", "int"} | {"hex", "text"}]}`。
    """

    CLASS = "1.3.6.1.2.1.47.1.1.1.1.5"
    SERIAL = "1.3.6.1.2.1.47.1.1.1.1.11"
    PARENT = "1.3.6.1.2.1.47.1.1.1.1.4"

    @classmethod
    def _column(cls, base, rows, completed=True):
        return {
            "oid_base": base, "completed": completed,
            "stop_reason": "end_of_column" if completed else "timeout",
            "values": [{"oid": f"{base}.{idx}", **payload} for idx, payload in rows],
        }

    @classmethod
    def _blob(cls, classes, serials, parents, *, completed=True):
        return {
            "ent_class": cls._column(cls.CLASS, classes, completed),
            "ent_serial": cls._column(cls.SERIAL, serials, completed),
            "ent_contained_in": cls._column(cls.PARENT, parents, completed),
        }

    def test_chassis_row_is_selected_over_parts(self):
        """407 实测形态：chassis 有整机号、MPU module 复制了同一个号、
        光模块 port 行有自己的部件号 `A4FBLBM`——只认 chassis 行。"""
        blob = self._blob(
            classes=[(16777216, {"int": 3}), (16842753, {"int": 9}),
                     (16850178, {"int": 10})],
            serials=[(16777216, {"hex": "344532334230313432373935", "text": "4E23B0142795"}),
                     (16842753, {"hex": "344532334230313432373935", "text": "4E23B0142795"}),
                     (16850178, {"hex": "413446424c424d", "text": "A4FBLBM"})],
            parents=[(16777216, {"int": 0}), (16842753, {"int": 16777216}),
                     (16850178, {"int": 16842753})],
        )
        self.assertEqual(parse_entity_serial(blob), "4E23B0142795")

    def test_port_serials_are_never_selected_without_a_chassis(self):
        """chassis 缺号、唯一非空行是 port（光模块条码）→ None：port 永不进回退。"""
        blob = self._blob(
            classes=[(1, {"int": 10})],
            serials=[(1, {"hex": "413446424c424d", "text": "A4FBLBM"})],
            parents=[(1, {"int": 1})],
        )
        self.assertIsNone(parse_entity_serial(blob))

    def test_s2700_empty_chassis_falls_back_to_the_sole_module(self):
        """V100R006 三台真机形态（.21/.22/.25，dump_s2700_rows.txt）：chassis 行
        serial 恒空、19 位 ESN 在唯一 module 行、port 行带光模块条码
        `EC142100250030`——回退选 module，port 的号被 class 挡住。
        `display elabel` 的 [Main_Board] BarCode 与该 module serial 逐字相同。"""
        blob = self._blob(
            classes=[(67108867, {"int": 3}), (67108869, {"int": 5}),
                     (67108873, {"int": 9}), (67240014, {"int": 10}),
                     (67240078, {"int": 10})],
            serials=[(67108867, {"hex": "", "text": ""}),
                     (67108869, {"hex": "", "text": ""}),
                     (67108873, {"hex": "3231303233353233333231304a39303030333637",
                                 "text": "210235233210J9000367"}),
                     (67240014, {"hex": "", "text": ""}),
                     (67240078, {"hex": "4543313432313030323530303330202020",
                                 "text": "EC142100250030  "})],
            parents=[(67108867, {"int": 0}), (67108869, {"int": 67108867}),
                     (67108873, {"int": 67108869}),
                     (67240014, {"int": 67108873}), (67240078, {"int": 67108873})],
        )
        self.assertEqual(parse_entity_serial(blob), "210235233210J9000367")

    def test_two_nonempty_modules_stay_none(self):
        """chassis 缺号 + **两个**非空 module（框式/堆叠的板卡号）→ None：
        哪个 module 都不等于整机，≥2 行留空不猜。"""
        blob = self._blob(
            classes=[(1, {"int": 3}), (2, {"int": 9}), (3, {"int": 9})],
            serials=[(1, {"hex": "", "text": ""}),
                     (2, {"hex": "41", "text": "MOD-A"}),
                     (3, {"hex": "42", "text": "MOD-B"})],
            parents=[(1, {"int": 0}), (2, {"int": 1}), (3, {"int": 1})],
        )
        self.assertIsNone(parse_entity_serial(blob))

    def test_empty_chassis_serial_stays_none_even_with_part_serials(self):
        """chassis 行 serial 为空串（RFC 4133 的「认不出」形态）、部件行有号 → None。"""
        blob = self._blob(
            classes=[(1, {"int": 3}), (2, {"int": 10})],
            serials=[(1, {"hex": "", "text": ""}),
                     (2, {"hex": "413446424c424d", "text": "A4FBLBM"})],
            parents=[(1, {"int": 0}), (2, {"int": 1})],
        )
        self.assertIsNone(parse_entity_serial(blob))

    def test_chassis_with_a_parent_is_not_the_root(self):
        """class=3 但 contained_in ≠ 0 → 不当树根。交集判据比 SNMP::Info 的并集保守。"""
        blob = self._blob(
            classes=[(1, {"int": 3})],
            serials=[(1, {"hex": "344532", "text": "4E"})],
            parents=[(1, {"int": 9})],
        )
        self.assertIsNone(parse_entity_serial(blob))

    def test_incomplete_column_is_not_serial(self):
        """3172 实测形态：ENTITY 子树不响应，列全 timeout → 抛 ColumnIncomplete。"""
        blob = self._blob(
            classes=[(1, {"int": 3})], serials=[], parents=[(1, {"int": 0})],
            completed=False,
        )
        with self.assertRaises(ColumnIncomplete) as ctx:
            parse_entity_serial(blob)
        self.assertEqual(ctx.exception.name, "ent_class")

    def test_completed_empty_tables_stay_none(self):
        """走完了但 0 行（设备不实现 entPhysicalTable）→ None，不是空串。"""
        blob = self._blob(classes=[], serials=[], parents=[])
        self.assertIsNone(parse_entity_serial(blob))

    def test_blob_without_entity_columns_is_silent(self):
        """离线夹具与 LLDP_LINK_COLUMNS 子集没有这三列：静默 None，不抛、不记 skipped。"""
        self.assertIsNone(parse_entity_serial({"if_name": {"completed": True, "values": []}}))

    def test_apply_side_columns_reports_serial_and_skips_the_write_without_session(self):
        """夹具轮（session=None）也能读出序列号进报告：报值、不写库、不进 skipped。"""
        blob = EntitySerialTests._blob(
            classes=[(1, {"int": 3})],
            serials=[(1, {"hex": "344532334230313432373935", "text": "4E23B0142795"})],
            parents=[(1, {"int": 0})],
        )
        report = apply_side_columns(None, 7, blob, now=NOW)
        self.assertEqual(report["serial"], "4E23B0142795")
        # 端口 / ARP / LLDP 列这次没带，它们进 skipped；实体三列**不进**——
        # 「夹具不带这几列」与「这几列残了」在报告里要能区分开。
        self.assertEqual(
            [name for name in report["skipped"] if name.startswith("ent_")], [])

    def test_arp_conflict_has_no_vlan(self):
        def cell(oid, **payload):
            return {"oid": oid, **payload}

        base_phys = "1.3.6.1.2.1.4.22.1.2"
        base_net = "1.3.6.1.2.1.4.22.1.3"
        base_type = "1.3.6.1.2.1.4.22.1.4"
        tail_a = "1.10.0.0.1"
        tail_b = "2.10.0.0.1"
        blob = {
            "arp_phys": {"completed": True, "oid_base": base_phys, "values": [
                cell(base_phys + "." + tail_a, hex="001631d964ee"),
                cell(base_phys + "." + tail_b, hex="001631efc141"),
            ]},
            "arp_net": {"completed": True, "oid_base": base_net, "values": [
                cell(base_net + "." + tail_a, text="10.0.0.1", text_encoding="utf-8"),
                cell(base_net + "." + tail_b, text="10.0.0.1", text_encoding="utf-8"),
            ]},
            "arp_type": {"completed": True, "oid_base": base_type, "values": [
                cell(base_type + "." + tail_a, int=3),
                cell(base_type + "." + tail_b, int=3),
            ]},
        }
        _rows, conflicts = parse_arp(blob)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["ip"], "10.0.0.1")
        self.assertNotIn("vlan", conflicts[0])


class SideWalkTests(unittest.TestCase):
    def test_octet_and_ip_address_keep_a_usable_form(self):
        class OctetString:
            def asOctets(self):
                return bytes.fromhex("001631d964ee")

        class IpAddress:
            def asOctets(self):
                return bytes((10, 0, 0, 1))

        mac = encode_varbind(OctetString())
        self.assertEqual(mac["hex"], "001631d964ee")
        ip = encode_varbind(IpAddress())
        self.assertNotIn("hex", ip)
        self.assertEqual(ip["text"], "10.0.0.1")

    def test_fixture_mac_walk_does_not_ask_for_side_columns(self):
        self.assertIsNone(side_column_walker(
            column_fn=None, walk_fn=object(), keys=None, side_walk=None,
        ))

    def test_prepared_blob_wins_over_a_live_walk(self):
        def prepared(_switch):
            return {"if_name": {"completed": True}}

        walker = side_column_walker(
            column_fn=prepared, walk_fn=None, keys=object(), side_walk=object(),
        )
        self.assertEqual(walker(SimpleNamespace(id=1), None), prepared(None))

    def test_live_walk_keeps_an_incomplete_column_off_the_mac_result(self):
        """旁路列残了只记入 skipped。函数自己不抛，MAC 轮的成败不在这里改。"""
        required = {IF_NAME, IF_DESCR, IF_ADMIN_STATUS, IF_OPER_STATUS}

        class Name:
            def asOctets(self):
                return b"GigabitEthernet0/0/9"

        class Number:
            def __int__(self):
                return 1

        async def fake(_credentials, _userdata, base, **kwargs):
            if base == IF_NAME:
                return [], {"completed": False, "stop_reason": "timeout"}
            sink = kwargs["row_sink"]
            if base in required:
                value = Name() if base == IF_DESCR else Number()
                sink(base + ".9", value)
            return [], {"completed": True, "stop_reason": "end_of_column"}

        blob = walk_side_columns(
            {"snmp_version": "v2c", "community": "fixture"}, walk_fn=fake,
        )
        self.assertEqual([name for name, _base in SIDE_COLUMNS], list(blob))
        self.assertFalse(blob["if_name"]["completed"])
        report = apply_side_columns(None, 1, blob, now=NOW)
        self.assertIn("if_name", report["skipped"])
        self.assertEqual(report["if_rows"], 0)


class CapacityTests(unittest.TestCase):
    def test_two_batches_do_not_recommend_a_replica_count(self):
        """**规则本身**要用显式传入的两批来验，不能拿「当前恰好有几批」当规则。

        第一版无参调用 `capacity_advice()` 后断言 `batches_observed == 2`、
        `suggested_w is None`。2026-10-17 第三批落地后无参调用变成 3 批、测试转红——
        **红的不是代码，是测试把「当时只有 2 批」这个事实当成了规则。**
        规则是「K=3 批才出数」，所以喂 2 批进去验它。
        """
        advice = capacity_advice([
            {"label": "批一", "load_p60": 19.020},
            {"label": "批二", "load_p60": 10.034},
        ])
        self.assertEqual(advice["batches_observed"], 2)
        self.assertIsNone(advice["suggested_w"])
        self.assertFalse(advice["sufficient"])
        self.assertIsNone(advice["spread"])
        self.assertEqual(advice["message"], "样本不足，不出建议副本数")
        self.assertFalse(advice["writes_collect_replicas"])

    def test_three_batches_recommend_the_median_and_spread(self):
        """三批齐了才出数，且**必须同时给 min / 中位 / max**（V7 §2.5，2026-10-17 定案）。

        只给单值会把 7~13 个副本的不确定性藏起来，所以 `spread` 是必需字段。
        """
        advice = capacity_advice([
            {"label": "批一", "load_p60": 19.020},
            {"label": "批二", "load_p60": 10.034},
            {"label": "批三", "load_p60": 12.810},
        ])
        self.assertEqual(advice["batches_observed"], 3)
        self.assertTrue(advice["sufficient"])
        self.assertEqual(advice["suggested_w"], 19)        # w_rec(12.810) = ceil(12.810/0.7)
        spread = advice["spread"]
        self.assertAlmostEqual(spread["load_min"], 10.034, places=3)
        self.assertAlmostEqual(spread["load_median"], 12.810, places=3)
        self.assertAlmostEqual(spread["load_max"], 19.020, places=3)
        self.assertEqual(spread["w_rec_min"], 15)
        self.assertEqual(spread["w_rec_median"], 19)
        self.assertEqual(spread["w_rec_max"], 28)
        self.assertAlmostEqual(spread["ratio"], 1.90, places=2)
        # **建议只是预览**：无论如何都不写运行值
        self.assertFalse(advice["writes_collect_replicas"])

    def test_the_third_batch_is_hardened_against_test_cleanup(self):
        """第三批在代码里有固化常量，**`test/` 被清理也不会让向导退化成「样本不足」**。

        AGENTS.md 写明 `test/` 是可随时清理的临时工作区，而前两批是从那里现算的——
        **产品行为不该依赖临时目录。**
        """
        from netpulse.wizard import E1_20261017, w_rec

        self.assertAlmostEqual(E1_20261017["load_p60"], 12.810, places=3)
        self.assertEqual(E1_20261017["devices"], 77)
        self.assertEqual(E1_20261017["slow_count"], 19)
        self.assertEqual(w_rec(E1_20261017["load_p60"]), 19)

    def test_observed_batches_match_the_documented_numbers(self):
        """三批都已落定，标签、`Load` 与慢台台数都要与文档一致（V7 §2.5）。"""
        advice = capacity_advice()
        self.assertEqual(advice["batches_observed"], 3)
        by_label = {row["label"]: row for row in advice["batches"]}
        upper = by_label["A4′ 7 列（2026-10-15）"]
        later = by_label["8 列含 ifLastChange（2026-10-16）"]
        third = by_label["8 列含 ifLastChange（2026-10-17 第三批）"]
        self.assertAlmostEqual(upper["load_p60"], 19.020, places=3)
        self.assertEqual(upper["w_rec"], 28)
        self.assertIn("上界", upper["note"])
        self.assertAlmostEqual(later["load_p60"], 10.034, places=3)
        self.assertEqual(later["w_rec"], 15)
        self.assertAlmostEqual(third["load_p60"], 12.810, places=3)
        self.assertEqual(third["w_rec"], 19)
        # 慢台台数由判据 `P95 > 2 × 本批中位` 得出，2026-10-17 重跑 design_numbers.py 核对过。
        # ⚠ 此前有一版把 A4′ 填成 13 台（混进了「> 30 秒绝对阈值」的数），已订正为 27。
        self.assertEqual(upper["slow_count"], 27)
        self.assertEqual(later["slow_count"], 16)
        self.assertEqual(third["slow_count"], 19)


class BindSightingTests(unittest.TestCase):
    def test_existing_port_keeps_its_role_and_name(self):
        """有端口的交换机必须能绑上角色。缺 port_name 会在采集里变成 AttributeError。"""
        from netpulse.collect_store import bind_sightings
        from netpulse.settlement import PortState

        sightings, unknown = bind_sightings(
            [{"switch_id": 1, "port_ifindex": 7, "mac": "aa:bb:cc:dd:ee:ff"}],
            [PortState(1, 7, "uplink", port_name="GE0/0/1")],
        )
        self.assertEqual(unknown, 0)
        self.assertEqual(sightings[0].role, "uplink")
        self.assertEqual(sightings[0].port_name, "GE0/0/1")


if __name__ == "__main__":
    unittest.main()

class LivePvidTests(unittest.TestCase):
    """2026-11-19 P3：实时 PVID 的解析与 T4 强制。"""

    @staticmethod
    def _column(base, rows):
        return {"completed": True, "oid_base": base,
                "values": [{"oid": f"{base}.{index}", "int": value}
                           for index, value in rows]}

    def test_bridge_map_and_pvid_are_joined(self):
        blob = {
            "bridge_ifindex": self._column(BRIDGE_BASE_PORT_IFINDEX,
                                           [(1, 5), (2, 6), (3, 9)]),
            "pvid_qbridge": self._column(DOT1Q_PVID,
                                         [(1, 321), (2, 3500), (3, 177)]),
        }
        bridges = parse_bridge_ifindex(blob)
        self.assertEqual(bridges, {1: 5, 2: 6, 3: 9})
        rows = parse_pvid(blob, bridges)
        self.assertEqual({row["port_ifindex"]: row["pvid"] for row in rows},
                         {5: 321, 6: 3500, 9: 177})

    def test_incomplete_bridge_map_is_skipped_not_reused(self):
        blob = {
            "bridge_ifindex": {"completed": False, "stop_reason": "timeout",
                               "oid_base": BRIDGE_BASE_PORT_IFINDEX, "values": []},
            "pvid_qbridge": self._column(DOT1Q_PVID, [(1, 321)]),
        }
        with self.assertRaises(ColumnIncomplete):
            parse_bridge_ifindex(blob)

    def test_switch_with_open_isolate_forces_t4_every_round(self):
        # round_no 不让 T4 到点：round_no=1、switch_id=7 → 1 % 60 != 7 % 60
        self.assertNotIn("T4", tiers_for_switch(7, 1, "T0,T1,T2,T3,T4"))
        self.assertIn("T4", tiers_for_switch(7, 1, "T0,T1,T2,T3,T4", force_t4=True))
