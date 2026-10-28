"""端口面板的布局契约（V7 §二十五）。**不连设备、不连达梦**。

`build_port_panel` 只读库，所以这里用内存 SQLite 建同一套模型跑真实查询——
比手写 `FakeSession` 更接近生产：`released == False` 这类方言敏感的写法、
`order_by`、默认值全都会真的执行一遍。模型本身只用标准 SQLAlchemy 类型
（AGENTS.md 的达梦约束），所以 SQLite 建得起来。

钉的性质（每条都是「只看页面看不出来」的）：

- 端口名不统一：全名 / 缩写 `GE` / 数字开头 `10GE`、`40GE`，都要落进对的格子；
- **同一舱内按家族分块**（GE / XGE / 10GE / MEth…），不按序号混排——
  `GE0/0/1` 紧贴 `XGE0/0/1` 时两格都叫「1 号」，人只能靠前缀分辨；
- 聚合口（`Eth-Trunk`）**不进网格**，`MEth` **是**物理管理口（也不能进逻辑区）；
- 「没采过」不能画成 `up`：`last_poll_time` 为空时 `admin` / `oper` 必须是 `None`；
- 恒定空列（`native_vlan` / `voice_vlan` / `poe_enabled`）**不出现在契约里**——
  出现就会被前端渲染成「没有」；
- 聚合成员没有库列，只能从**配置备份原文**读（`eth-trunk N`）；成员口要挂角标，
  聚合口的 trunk VLAN 要补库里的空，且**库优先、备份只补空**；
- `stale` 跟 `/collect/freshness` 用同一个 `2 × P` 口径，从未采集不算过期。
"""

import unittest
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.errors import ApiError
from netpulse.models import Base, BlockRecord, ConfigBackup, LldpNeighbor, Switch, SwitchPort
from netpulse.port_panel_service import (
    aggregate_badge,
    build_port_panel,
    family_of,
    media_of,
    parse_port_name,
    short_name,
)

NOW = datetime(2026, 10, 28, 9, 0, 0)
FRESH = NOW - timedelta(seconds=30)
STALE_AT = NOW - timedelta(hours=3)
SWITCH_ID = 320


def make_session() -> Session:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def seed(session: Session, ports, *, last_collect_time=FRESH, **switch_fields) -> Switch:
    row = Switch(
        id=SWITCH_ID,
        name="241.12|17#_SBJ_HJ",
        ip_address="10.0.0.1",
        vendor="huawei",
        model="S5735S-S48T4X-A",
        firmware_version="V200R022C00SPC500",
        is_active=True,
        last_collect_time=last_collect_time,
        **switch_fields,
    )
    session.add(row)
    session.add_all(ports)
    session.commit()
    return row


def port(ifindex: int, name: str, **fields) -> SwitchPort:
    return SwitchPort(
        switch_id=SWITCH_ID, port_ifindex=ifindex, port_name=name, **fields,
    )


def add_backup(session: Session, text: str, *, created_at=FRESH) -> ConfigBackup:
    row = ConfigBackup(
        switch_id=SWITCH_ID, content=text, size_bytes=len(text.encode("utf-8")),
        checksum="0" * 64, created_at=created_at,
    )
    session.add(row)
    session.commit()
    return row


def panel(session: Session, *, period_sec: int = 90, switch_id: int = SWITCH_ID) -> dict:
    return build_port_panel(session, switch_id, now=NOW, period_sec=period_sec)


def cells(view: dict) -> list[dict]:
    return [cell for bay in view["bays"] for group in bay["groups"] for cell in group["cells"]]


def groups(view: dict, bay_index: int = 0) -> list[dict]:
    return view["bays"][bay_index]["groups"]


def names_of(group: dict) -> list[str]:
    return [cell["name"] for cell in group["cells"]]


def by_name(view: dict, name: str) -> dict:
    for cell in cells(view):
        if cell["name"] == name:
            return cell
    raise AssertionError(f"{name} 不在面板里：{[c['name'] for c in cells(view)]}")


class NameParsingTests(unittest.TestCase):
    def test_full_name_splits_into_unit_slot_index(self):
        self.assertEqual(parse_port_name("GigabitEthernet0/0/1")[1], (0, 0, 1))
        self.assertEqual(parse_port_name("XGigabitEthernet1/0/24")[1], (1, 0, 24))
        self.assertEqual(parse_port_name("MEth0/0/1")[1], (0, 0, 1))

    def test_digit_leading_prefixes_keep_their_prefix(self):
        """`10GE` / `40GE` 以数字开头：前缀白名单正则会把它吃成序号，这里必须原样留下。"""
        self.assertEqual(parse_port_name("40GE0/0/1"), ("40GE", (0, 0, 1)))
        self.assertEqual(parse_port_name("10GE0/0/2"), ("10GE", (0, 0, 2)))
        self.assertEqual(parse_port_name("100GE2/1/3"), ("100GE", (2, 1, 3)))

    def test_two_level_name_uses_slot_as_first_number(self):
        self.assertEqual(parse_port_name("GE0/1"), ("GE", (0, 0, 1)))
        self.assertEqual(parse_port_name("GE1/2"), ("GE", (0, 1, 2)))

    def test_subinterface_keeps_the_parent_position(self):
        """子接口不单独成格：线性渲染下同位置的两格不会互相覆盖。"""
        self.assertEqual(parse_port_name("GE0/0/1.100"), ("GE", (0, 0, 1)))

    def test_unparsable_returns_none(self):
        self.assertIsNone(parse_port_name(""))
        self.assertIsNone(parse_port_name(None))

    def test_short_name_is_display_only(self):
        """缩写只用于显示。端口名的真相是 `ifName`，下发一律用全名。"""
        self.assertEqual(short_name("GigabitEthernet0/0/1"), "GE0/0/1")
        self.assertEqual(short_name("XGigabitEthernet0/0/1"), "XGE0/0/1")
        self.assertEqual(short_name("Ethernet0/0/1"), "Eth0/0/1")
        # 本来就是短名 / 数字开头的，原样返回，不做二次替换
        self.assertEqual(short_name("GE0/0/1"), "GE0/0/1")
        self.assertEqual(short_name("40GE0/0/1"), "40GE0/0/1")
        self.assertEqual(short_name("MEth0/0/1"), "MEth0/0/1")

    def test_media_is_inferred_by_prefix_only(self):
        self.assertEqual(media_of("GigabitEthernet0/0/1"), "ge")
        self.assertEqual(media_of("XGigabitEthernet0/0/1"), "xge")
        self.assertEqual(media_of("40GE0/0/1"), "40ge")
        self.assertEqual(media_of("MEth0/0/1"), "mgmt")
        self.assertEqual(media_of("Ethernet0/0/1"), "fe")
        self.assertIsNone(media_of("Eth-Trunk1"))


class RegularSwitchTests(unittest.TestCase):
    """28 口常规台：单舱、全名、一半 up 一半 down。"""

    def setUp(self):
        self.session = make_session()
        ports = []
        for index in range(1, 29):
            up = index <= 8
            ports.append(port(
                index, f"GigabitEthernet0/0/{index}",
                admin_status="up", oper_status="up" if up else "down",
                role="user", access_vlan=321, link_type="access",
                mac_count=index if up else 0, last_poll_time=FRESH,
            ))
        # 一行采集之前手工建的口：没有 last_poll_time，状态不是设备事实
        ports.append(port(99, "GigabitEthernet0/0/29", role="unknown"))
        seed(self.session, ports)

    def tearDown(self):
        self.session.close()

    def test_single_bay_is_labelled_as_front_panel(self):
        view = panel(self.session)
        self.assertEqual(len(view["bays"]), 1)
        bay = view["bays"][0]
        self.assertEqual((bay["unit"], bay["slot"]), (0, 0))
        self.assertEqual(bay["label"], "前面板")
        # 全名一台只有一族口：一个分组，口数按分组摊平后仍是 29
        self.assertEqual([g["family"] for g in bay["groups"]], ["ge"])
        self.assertEqual(len(cells(view)), 29)

    def test_stats_count_status_and_not_polled(self):
        stats = panel(self.session)["stats"]
        self.assertEqual(stats["physical"], 29)
        self.assertEqual(stats["logical"], 0)
        self.assertEqual(stats["up"], 8)
        self.assertEqual(stats["down"], 20)
        # 第 29 口没有 last_poll_time：不能算 down，必须是「未采集」
        self.assertEqual(stats["not_polled"], 1)
        self.assertEqual(stats["bays"], 1)

    def test_not_polled_has_no_status(self):
        """默认值 `up` / `down` 不是事实。没采过就一个状态都不给。"""
        cell = by_name(panel(self.session), "GigabitEthernet0/0/29")
        self.assertIsNone(cell["admin"])
        self.assertIsNone(cell["oper"])
        # `media` 是**按名字推断**的，与采没采到无关，仍要给
        self.assertEqual(cell["media"], "ge")

    def test_access_vlan_is_reported_as_known(self):
        cell = by_name(panel(self.session), "GigabitEthernet0/0/1")
        self.assertEqual(cell["vlan"], 321)
        self.assertTrue(cell["vlan_known"])
        self.assertIsNone(cell["allowed_vlans"])
        self.assertFalse(cell["blocked"])
        self.assertEqual(cell["neighbors"], [])
        self.assertEqual(cell["flags"], [])
        self.assertEqual(cell["role"], "user")
        self.assertEqual(cell["kind"], "port")

    def test_cells_are_ordered_by_index_in_the_bay(self):
        view = panel(self.session)
        indexes = [cell["port_ifindex"] for cell in cells(view)]
        # 第 29 口的 ifIndex 是 99（手工建行，不按序号递增），按「名字里的序号」排仍在最后
        self.assertEqual(indexes, list(range(1, 29)) + [99])


class FamilyGroupingTests(unittest.TestCase):
    """舱内按端口家族分组（2026-10-28 现场反馈）。

    241.12（320）是 24 个 `GigabitEthernet0/0/1..24` + 4 个 `XGigabitEthernet0/0/1..4`，
    全在同一个 `unit/slot` 里。**按序号混排会让 `GE0/0/1` 紧贴 `XGE0/0/1`**——
    两格都叫「1 号」，人得读前缀才知道哪个是哪个。分组后 GE 一整块、XGE 一整块。
    """

    def test_ge_and_xge_are_not_interleaved(self):
        session = make_session()
        ports = [
            port(index, f"GigabitEthernet0/0/{index}", oper_status="up", last_poll_time=FRESH)
            for index in range(1, 25)
        ] + [
            port(24 + index, f"XGigabitEthernet0/0/{index}", oper_status="down",
                 last_poll_time=FRESH)
            for index in range(1, 5)
        ]
        seed(session, ports)
        view = panel(session)
        self.assertEqual([g["family"] for g in groups(view)], ["ge", "xge"])
        self.assertEqual(
            [cell["short"] for cell in cells(view)],
            [f"GE0/0/{i}" for i in range(1, 25)] + [f"XGE0/0/{i}" for i in range(1, 5)],
        )
        self.assertEqual(view["stats"]["physical"], 28)
        self.assertEqual(view["stats"]["up"], 24)
        self.assertEqual(view["stats"]["down"], 4)
        session.close()

    def test_management_port_is_its_own_group_at_the_end(self):
        """`MEth` 的 ifIndex 比所有业务口都小，但它是管理口，单列一块放最后。"""
        session = make_session()
        seed(session, [
            port(5, "MEth0/0/1", admin_status="up", oper_status="down",
                 role="management", last_poll_time=FRESH),
            port(6, "GigabitEthernet0/0/1", admin_status="up", oper_status="up",
                 last_poll_time=FRESH),
            port(30, "XGigabitEthernet0/0/1", admin_status="up", oper_status="up",
                 last_poll_time=FRESH),
        ])
        view = panel(session)
        self.assertEqual([g["family"] for g in groups(view)], ["ge", "xge", "mgmt"])
        self.assertEqual(groups(view)[-1]["label"], "MEth 管理口")
        session.close()

    def test_abbreviation_and_full_name_share_one_group(self):
        """`GE` 与 `GigabitEthernet` 是同一族：分组键取介质，不取前缀字符串。"""
        session = make_session()
        seed(session, [
            port(1, "GE0/0/1", last_poll_time=FRESH),
            port(2, "GigabitEthernet0/0/2", last_poll_time=FRESH),
            port(3, "10GE0/0/3", last_poll_time=FRESH),
        ])
        view = panel(session)
        self.assertEqual([g["family"] for g in groups(view)], ["ge", "10ge"])
        self.assertEqual(len(groups(view)[0]["cells"]), 2)
        session.close()

    def test_unknown_media_is_other_and_not_guessed(self):
        """认不出介质的归「其他」，**不给它编一个速率**，也不与已知的块混排。

        这条只在 `family_of()` 上钉得住：`port_kind()` 认的 10 个前缀
        **全都在 `_MEDIA` 里**，今天没有任何一个进网格的口会落到「其他」——
        它是给将来新前缀留的兜底，兜底也要有次序，不能抛或乱插。
        """
        self.assertEqual(family_of(""), ("other", 999, "其他"))
        self.assertEqual(family_of(None), ("other", 999, "其他"))
        self.assertIsNone(media_of("25GE0/0/1"))

    def test_group_shape_is_exactly_three_keys(self):
        session = make_session()
        seed(session, [port(1, "GigabitEthernet0/0/1", last_poll_time=FRESH)])
        view = panel(session)
        self.assertEqual(set(groups(view)[0]), {"family", "label", "cells"})
        self.assertEqual(set(view["bays"][0]), {"unit", "slot", "label", "groups"})
        session.close()


class FiveBaySwitchTests(unittest.TestCase):
    """818（8.2|Router）：5 个 `unit/slot`、4 种前缀、101 口。验收顺序必须先验它。"""

    def setUp(self):
        self.session = make_session()
        ports = []
        ifindex = 1
        layout = [(0, 0, 20), (1, 0, 20), (1, 1, 20), (2, 0, 20), (2, 1, 21)]
        for unit, slot, count in layout:
            for index in range(1, count + 1):
                # 舱内混用四种前缀：前 17 个 GE，再 XGE / 10GE / 40GE
                if index <= count - 3:
                    name = f"GigabitEthernet{unit}/{slot}/{index}"
                elif index == count - 2:
                    name = f"XGigabitEthernet{unit}/{slot}/{index}"
                elif index == count - 1:
                    name = f"10GE{unit}/{slot}/{index}"
                else:
                    name = f"40GE{unit}/{slot}/{index}"
                ports.append(port(
                    ifindex, name, admin_status="up", oper_status="up",
                    role="user", last_poll_time=FRESH,
                ))
                ifindex += 1
        self.total = ifindex - 1
        seed(self.session, ports)

    def tearDown(self):
        self.session.close()

    def test_101_ports_split_into_five_bays(self):
        view = panel(self.session)
        self.assertEqual(self.total, 101)
        self.assertEqual(len(view["bays"]), 5)
        self.assertEqual(
            [(bay["unit"], bay["slot"]) for bay in view["bays"]],
            [(0, 0), (1, 0), (1, 1), (2, 0), (2, 1)],
        )
        self.assertEqual(len(cells(view)), 101)
        self.assertEqual(view["stats"]["bays"], 5)
        self.assertEqual(view["stats"]["up"], 101)

    def test_multi_bay_labels_are_not_front_panel(self):
        labels = [bay["label"] for bay in panel(self.session)["bays"]]
        self.assertEqual(labels, [
            "unit 0 / slot 0", "unit 1 / slot 0", "unit 1 / slot 1",
            "unit 2 / slot 0", "unit 2 / slot 1",
        ])

    def test_every_prefix_lands_in_its_own_bay(self):
        view = panel(self.session)
        for bay in view["bays"]:
            names = [cell["name"] for group in bay["groups"] for cell in group["cells"]]
            unit, slot = bay["unit"], bay["slot"]
            for name in names:
                self.assertTrue(
                    name.endswith(f"{unit}/{slot}/"
                                   f"{name.rsplit('/', 1)[1]}"),
                    name,
                )
        cell = by_name(view, "40GE2/1/21")
        self.assertEqual(cell["media"], "40ge")
        self.assertEqual(cell["short"], "40GE2/1/21")
        self.assertEqual(by_name(view, "10GE2/1/20")["media"], "10ge")
        self.assertEqual(by_name(view, "XGigabitEthernet2/1/19")["short"], "XGE2/1/19")

    def test_four_prefixes_in_one_bay_split_into_four_groups(self):
        """一个舱里混着 GE / XGE / 10GE / 40GE：**四块**，不是一列按序号混排。"""
        last = panel(self.session)["bays"][-1]
        self.assertEqual([g["family"] for g in last["groups"]],
                         ["ge", "10ge", "xge", "40ge"])
        self.assertEqual([g["label"] for g in last["groups"]],
                         ["GE", "10GE", "XGE", "40GE"])
        for group in last["groups"]:
            indexes = [cell["name"].rsplit("/", 1)[1] for cell in group["cells"]]
            self.assertEqual(indexes, sorted(indexes, key=int), group["family"])


class LogicalPortTests(unittest.TestCase):
    def test_aggregate_goes_to_logical_not_a_grid_cell(self):
        session = make_session()
        seed(session, [
            port(1, "GigabitEthernet0/0/1", admin_status="up", oper_status="up",
                 role="user", last_poll_time=FRESH),
            port(42, "Eth-Trunk1", admin_status="up", oper_status="up",
                 role="unknown", mac_count=218, last_poll_time=FRESH),
        ])
        view = panel(session)
        self.assertEqual([c["name"] for c in cells(view)], ["GigabitEthernet0/0/1"])
        self.assertEqual(len(view["logical"]), 1)
        trunk = view["logical"][0]
        self.assertEqual(trunk["name"], "Eth-Trunk1")
        self.assertEqual(trunk["kind"], "aggregate")
        # 聚合口不写 role：采集可以给建议，但不能替人断定它是上联
        self.assertEqual(trunk["role"], "unknown")
        self.assertEqual(trunk["mac_count"], 218)
        self.assertEqual(view["stats"]["logical"], 1)
        self.assertEqual(view["stats"]["physical"], 1)
        session.close()

    def test_meth_is_a_physical_management_port(self):
        """`MEth` 是带外管理口，**不是**逻辑口：它得占一个格子。"""
        session = make_session()
        seed(session, [
            port(1, "MEth0/0/1", admin_status="up", oper_status="down",
                 role="management", last_poll_time=FRESH),
        ])
        view = panel(session)
        self.assertEqual(view["logical"], [])
        cell = by_name(view, "MEth0/0/1")
        self.assertEqual(cell["kind"], "port")
        self.assertEqual(cell["media"], "mgmt")
        self.assertEqual(cell["role"], "management")
        session.close()

    def test_unknown_name_is_shown_in_logical_not_dropped(self):
        """端口表里的行全是采集写的，少画一行比画错更难发现。"""
        session = make_session()
        seed(session, [port(7, "InLoopBack0", role="unknown", last_poll_time=FRESH)])
        view = panel(session)
        self.assertEqual(cells(view), [])
        self.assertEqual([item["name"] for item in view["logical"]], ["InLoopBack0"])
        self.assertEqual(view["logical"][0]["kind"], "skip")
        session.close()

    def test_ge_abbreviation_and_full_name_coexist(self):
        session = make_session()
        seed(session, [
            port(1, "GE0/0/1", admin_status="up", oper_status="up", last_poll_time=FRESH),
            port(2, "GigabitEthernet0/0/2", admin_status="up", oper_status="down",
                 last_poll_time=FRESH),
        ])
        view = panel(session)
        self.assertEqual(by_name(view, "GE0/0/1")["short"], "GE0/0/1")
        self.assertEqual(by_name(view, "GE0/0/1")["media"], "ge")
        self.assertEqual(by_name(view, "GigabitEthernet0/0/2")["media"], "ge")
        self.assertEqual(len(view["bays"]), 1)
        session.close()


class TruthfulnessTests(unittest.TestCase):
    def test_trunk_reports_allowed_vlans_separately(self):
        session = make_session()
        seed(session, [
            port(1, "GigabitEthernet0/0/1", admin_status="up", oper_status="up",
                 role="uplink", link_type="trunk", allowed_vlans="177 189 to 191 241",
                 access_vlan=None, last_poll_time=FRESH),
        ])
        cell = by_name(panel(session), "GigabitEthernet0/0/1")
        self.assertEqual(cell["allowed_vlans"], "177 189 to 191 241")
        self.assertIsNone(cell["vlan"])
        # 没采到 access VLAN 不等于「VLAN 1」或「无 VLAN」
        self.assertFalse(cell["vlan_known"])
        session.close()

    def test_neighbors_and_cascade_flag(self):
        session = make_session()
        seed(session, [
            port(1, "GigabitEthernet0/0/1", admin_status="up", oper_status="up",
                 mac_count=9, suspect_cascade=True, last_poll_time=FRESH),
        ])
        session.add_all([
            LldpNeighbor(switch_id=SWITCH_ID, local_port_ifindex=1,
                         remote_sys_name="219.12|ACCESS", matched_switch_id=12),
            LldpNeighbor(switch_id=SWITCH_ID, local_port_ifindex=1,
                         remote_sys_name="240.1|AP", matched_switch_id=None),
            LldpNeighbor(switch_id=SWITCH_ID, local_port_ifindex=None,
                         remote_sys_name="对不上 ifIndex 的邻居", matched_switch_id=None),
        ])
        session.commit()
        cell = by_name(panel(session), "GigabitEthernet0/0/1")
        self.assertEqual(cell["flags"], ["suspect_cascade"])
        self.assertEqual(cell["neighbors"], [
            {"sys_name": "219.12|ACCESS", "switch_id": 12},
            {"sys_name": "240.1|AP", "switch_id": None},
        ])
        session.close()

    def test_blocked_only_counts_unreleased_records(self):
        session = make_session()
        seed(session, [
            port(1, "GigabitEthernet0/0/1", admin_status="down", oper_status="down",
                 last_poll_time=FRESH),
            port(2, "GigabitEthernet0/0/2", admin_status="up", oper_status="up",
                 last_poll_time=FRESH),
        ])
        session.add_all([
            BlockRecord(switch_id=SWITCH_ID, port_ifindex=1, port_name="GigabitEthernet0/0/1",
                        action_taken="shutdown", result="success", released=False,
                        mac_address="aa:bb:cc:dd:ee:01", created_at=NOW),
            BlockRecord(switch_id=SWITCH_ID, port_ifindex=2, port_name="GigabitEthernet0/0/2",
                        action_taken="shutdown", result="success", released=True,
                        mac_address="aa:bb:cc:dd:ee:02", created_at=NOW),
        ])
        session.commit()
        view = panel(session)
        self.assertTrue(by_name(view, "GigabitEthernet0/0/1")["blocked"])
        self.assertFalse(by_name(view, "GigabitEthernet0/0/2")["blocked"])
        self.assertEqual(view["stats"]["blocked"], 1)
        session.close()

    def test_empty_columns_are_not_in_the_contract(self):
        """`native_vlan` / `voice_vlan` / `poe_enabled` 全库从未写入，**不许**出现在契约里。

        **聚合成员不在此列**（2026-10-28 改）：它没有库列，但能从配置备份原文推出来，
        所以以 `members` 进契约，并且 `None`（不知道）与 `[]`（配置里没有）分开。
        """
        session = make_session()
        seed(session, [
            port(1, "GigabitEthernet0/0/1", last_poll_time=FRESH),
            port(2, "Eth-Trunk1", last_poll_time=FRESH),
        ])
        view = panel(session)
        allowed = {
            "port_ifindex", "name", "short", "kind", "media", "admin", "oper",
            "role", "vlan", "vlan_known", "allowed_vlans", "aggregate", "mac_count",
            "blocked", "neighbors", "flags",
        }
        for cell in cells(view):
            self.assertEqual(set(cell), allowed)
        logical_allowed = {
            "port_ifindex", "name", "short", "kind", "role", "admin", "oper",
            "link_type", "vlan", "vlan_known", "allowed_vlans", "members",
            "mac_count", "blocked",
        }
        for item in view["logical"]:
            self.assertEqual(set(item), logical_allowed)
        self.assertEqual(set(view), {
            "switch", "collected_at", "config_backup_at", "stale", "bays", "logical", "stats",
        })
        session.close()


#: 2894（192.128.241.253）真实配置的裁剪版：一个 trunk 聚合口、两个成员口，
#: 另有一个普通 access 口作对照。行文取自该台 2026-10-19 的 `config_backups`。
CONFIG_2894 = """#
sysname 241.253|XH-HJ|301#
#
interface Eth-Trunk1
 description XGE3/XGE4-->KeBaoZhongXing
 port link-type trunk
 port trunk allow-pass vlan 10 177 to 180 182 241 251
#
interface XGigabitEthernet0/0/1
 port link-type access
 port default vlan 321
#
interface XGigabitEthernet0/0/3
 description -->KeBaoZhongXing
 eth-trunk 1
#
interface XGigabitEthernet0/0/4
 description -->KeBaoZhongXing
 eth-trunk 1
#
return
"""


def aggregate_ports():
    return [
        port(1, "XGigabitEthernet0/0/1", admin_status="up", oper_status="up",
             role="user", link_type="access", access_vlan=321, last_poll_time=FRESH),
        port(3, "XGigabitEthernet0/0/3", admin_status="up", oper_status="down",
             role="uplink", last_poll_time=FRESH),
        port(4, "XGigabitEthernet0/0/4", admin_status="up", oper_status="up",
             role="uplink", last_poll_time=FRESH),
        port(43, "Eth-Trunk1", admin_status="up", oper_status="up",
             role="unknown", mac_count=9, last_poll_time=FRESH),
    ]


class AggregateTests(unittest.TestCase):
    """聚合口：成员关系与 trunk VLAN 只能从配置备份读出来（V7 §25.9）。

    **库里没有「成员」这一列**，聚合口的链路三列至今为空（它们进端口表晚于
    现存备份）。所以这里钉的不是「能不能显示」，而是三条来源口径：
    库优先还是备份优先、`None`（不知道）与 `[]`（配置里没有）怎么分、
    配置块名（可能是短名）与行名（ifName）怎么对齐。
    """

    def test_members_and_trunk_vlans_come_from_the_backup(self):
        session = make_session()
        seed(session, aggregate_ports())
        add_backup(session, CONFIG_2894)
        view = panel(session)
        trunk = view["logical"][0]
        self.assertEqual(trunk["kind"], "aggregate")
        self.assertEqual(trunk["link_type"], "trunk")
        self.assertIsNone(trunk["vlan"])
        # trunk 口没有 access VLAN：`False` 是「没采到」，不是「VLAN 1」
        self.assertFalse(trunk["vlan_known"])
        self.assertEqual(trunk["allowed_vlans"], "10 177 to 180 182 241 251")
        self.assertEqual([m["short"] for m in trunk["members"]], ["XGE0/0/3", "XGE0/0/4"])
        self.assertEqual(trunk["members"][0]["port_ifindex"], 3)
        self.assertEqual(trunk["members"][0]["oper"], "down")
        self.assertEqual(view["config_backup_at"], "2026-10-28T08:59:30Z")
        # 成员格子挂角标；同一个舱里的非成员不挂
        self.assertEqual(by_name(view, "XGigabitEthernet0/0/3")["aggregate"],
                         {"name": "Eth-Trunk1", "badge": "T1"})
        self.assertIsNone(by_name(view, "XGigabitEthernet0/0/1")["aggregate"])
        session.close()

    def test_db_columns_win_over_the_backup_as_a_whole(self):
        """库里有 `link_type` 就整组用库里的。

        **不逐字段各取一边**：这三列是同一次解析写进来的，混着取会拼出
        「access 配 trunk 放行列表」这种设备上不存在的状态。
        """
        session = make_session()
        seed(session, [
            port(43, "Eth-Trunk1", admin_status="up", oper_status="up",
                 link_type="access", access_vlan=106, last_poll_time=FRESH),
        ])
        add_backup(session, CONFIG_2894)
        trunk = panel(session)["logical"][0]
        self.assertEqual(trunk["link_type"], "access")
        self.assertEqual(trunk["vlan"], 106)
        self.assertTrue(trunk["vlan_known"])
        self.assertIsNone(trunk["allowed_vlans"])
        # 成员关系与链路列是两件事：库里有 VLAN 也不妨碍从备份读成员
        self.assertEqual([m["short"] for m in trunk["members"]], ["XGE0/0/3", "XGE0/0/4"])
        session.close()

    def test_no_backup_means_members_unknown(self):
        """没有备份 → 成员 `None`，物理口也不能画聚合角标（不知道就别画）。"""
        session = make_session()
        seed(session, aggregate_ports())
        view = panel(session)
        trunk = view["logical"][0]
        self.assertIsNone(trunk["members"])
        self.assertIsNone(trunk["link_type"])
        self.assertIsNone(view["config_backup_at"])
        self.assertIsNone(by_name(view, "XGigabitEthernet0/0/3")["aggregate"])
        session.close()

    def test_trunk_block_without_member_lines_is_empty_not_unknown(self):
        """配置里确实没有成员（406 的 `Eth-Trunk0`）→ `[]`，不是「不知道」。"""
        session = make_session()
        seed(session, [port(43, "Eth-Trunk1", last_poll_time=FRESH)])
        add_backup(session, "#\ninterface Eth-Trunk1\n description 旧聚合口\n#\nreturn\n")
        view = panel(session)
        self.assertEqual(view["logical"][0]["members"], [])
        self.assertIsNotNone(view["config_backup_at"])
        session.close()

    def test_member_missing_from_port_table_is_listed_but_not_placed(self):
        """配置里有 `eth-trunk 1`、端口表里没有这一行：成员照列，状态留空。"""
        session = make_session()
        seed(session, [
            port(3, "XGigabitEthernet0/0/3", admin_status="up", oper_status="up",
                 last_poll_time=FRESH),
            port(43, "Eth-Trunk1", last_poll_time=FRESH),
        ])
        add_backup(session, CONFIG_2894)
        members = panel(session)["logical"][0]["members"]
        self.assertEqual([(m["name"], m["port_ifindex"]) for m in members], [
            ("XGigabitEthernet0/0/3", 3),
            ("XGigabitEthernet0/0/4", None),
        ])
        self.assertIsNone(members[1]["admin"])
        self.assertIsNone(members[1]["oper"])
        self.assertEqual(members[1]["short"], "XGE0/0/4")
        session.close()

    def test_config_short_name_maps_to_the_row_name(self):
        """块名可能是短名（407 那台只认短名），但成员一律按行名 ifName 显示。"""
        session = make_session()
        seed(session, [
            port(3, "GigabitEthernet0/0/3", admin_status="up", oper_status="up",
                 last_poll_time=FRESH),
            port(43, "Eth-Trunk1", last_poll_time=FRESH),
        ])
        add_backup(session, "#\ninterface Eth-Trunk1\n port link-type trunk\n"
                            " port trunk allow-pass vlan 177\n#\n"
                            "interface GE0/0/3\n eth-trunk 1\n#\nreturn\n")
        view = panel(session)
        member = view["logical"][0]["members"][0]
        self.assertEqual(member["name"], "GigabitEthernet0/0/3")
        self.assertEqual(member["port_ifindex"], 3)
        self.assertEqual(by_name(view, "GigabitEthernet0/0/3")["aggregate"]["badge"], "T1")
        session.close()

    def test_latest_backup_is_the_one_used(self):
        """旧备份的 VLAN 不能盖住新备份。`id desc` 才是「最新」。"""
        session = make_session()
        seed(session, [port(43, "Eth-Trunk1", last_poll_time=FRESH)])
        add_backup(session, "#\ninterface Eth-Trunk1\n port link-type trunk\n"
                            " port trunk allow-pass vlan 10\n#\nreturn\n")
        add_backup(session, "#\ninterface Eth-Trunk1\n port link-type trunk\n"
                            " port trunk allow-pass vlan 20\n#\nreturn\n",
                   created_at=NOW - timedelta(minutes=5))
        view = panel(session)
        self.assertEqual(view["logical"][0]["allowed_vlans"], "20")
        self.assertEqual(view["config_backup_at"], "2026-10-28T08:55:00Z")
        session.close()

    def test_only_aggregates_have_members(self):
        """SVI / 不认识的名字没有「成员」这个概念，给 `None` 而不是空清单。"""
        session = make_session()
        seed(session, [port(1, "InLoopBack0", last_poll_time=FRESH)])
        add_backup(session, CONFIG_2894)
        self.assertIsNone(panel(session)["logical"][0]["members"])
        session.close()

    def test_badge_is_display_only_and_never_guesses(self):
        self.assertEqual(aggregate_badge("Eth-Trunk1"), "T1")
        self.assertEqual(aggregate_badge("Eth-Trunk12"), "T12")
        # 认不出编号时不猜，给「聚合」两个字
        self.assertEqual(aggregate_badge("Eth-Trunk"), "聚合")
        self.assertEqual(aggregate_badge(None), "聚合")


class FreshnessTests(unittest.TestCase):
    def test_fresh_switch_is_not_stale(self):
        session = make_session()
        seed(session, [port(1, "GigabitEthernet0/0/1", last_poll_time=FRESH)])
        self.assertFalse(panel(session)["stale"])
        session.close()

    def test_switch_stopped_collecting_is_stale_at_twice_the_period(self):
        """10-27 / 10-28 两次采集停 16 小时：面板必须自己说出来。"""
        session = make_session()
        seed(session, [port(1, "GigabitEthernet0/0/1", last_poll_time=STALE_AT)],
             last_collect_time=STALE_AT)
        self.assertTrue(panel(session, period_sec=90)["stale"])
        session.close()

    def test_never_collected_is_not_stale(self):
        session = make_session()
        seed(session, [], last_collect_time=None)
        view = panel(session)
        self.assertFalse(view["stale"])
        session.close()

    def test_zero_ports_gives_empty_panel_and_switch_time(self):
        session = make_session()
        seed(session, [], last_collect_time=FRESH)
        view = panel(session)
        self.assertEqual(view["bays"], [])
        self.assertEqual(view["logical"], [])
        self.assertEqual(view["stats"], {
            "physical": 0, "logical": 0, "up": 0, "down": 0,
            "not_polled": 0, "blocked": 0, "unknown_role": 0, "bays": 0,
        })
        # 没有端口行时用整台的采集时间：面板的空态也要能说「什么时候采过」
        self.assertEqual(view["collected_at"], "2026-10-28T08:59:30Z")
        session.close()

    def test_collected_at_is_the_newest_port_poll_and_carries_utc_z(self):
        session = make_session()
        seed(session, [
            port(1, "GigabitEthernet0/0/1", last_poll_time=NOW - timedelta(minutes=10)),
            port(2, "GigabitEthernet0/0/2", last_poll_time=NOW - timedelta(minutes=2)),
        ])
        view = panel(session)
        self.assertEqual(view["collected_at"], "2026-10-28T08:58:00Z")
        self.assertTrue(view["collected_at"].endswith("Z"))
        session.close()

    def test_switch_header_is_copied_for_the_panel_title(self):
        session = make_session()
        seed(session, [])
        view = panel(session)
        self.assertEqual(view["switch"]["id"], SWITCH_ID)
        self.assertEqual(view["switch"]["name"], "241.12|17#_SBJ_HJ")
        self.assertEqual(view["switch"]["ip_address"], "10.0.0.1")
        self.assertEqual(view["switch"]["model"], "S5735S-S48T4X-A")
        session.close()


class SwitchLookupTests(unittest.TestCase):
    def test_unknown_switch_is_404(self):
        session = make_session()
        with self.assertRaises(ApiError) as caught:
            build_port_panel(session, 9999, now=NOW)
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(caught.exception.message, "switch")
        session.close()


if __name__ == "__main__":
    unittest.main()
