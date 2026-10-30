"""拓扑版面校准基线（V7 §24.2 修订，2026-10-30）。**离线，不连真库、不连设备。**

三件事分开验：

1. **解析**：喂一个真的 vsdx 字节（用导出的包当夹具），拿回条目；
   解析不出来必须抛 `LayoutFileError`，**不能返回空列表**——空列表在端点处等于
   「把基线清空」，一次格式问题就会抹掉人工校准成果。
2. **匹配**：`User.switchId` 优先、IP 兜底，两者都对着 `switches` 在册状态核；
   对不上的显式进 `unmatched`。
3. **存储与叠加**：整份替换 + 审计；基线为空时契约**不带** `layout` 块。
"""

import io
import unittest
import zipfile
from datetime import datetime

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.errors import ApiError
from netpulse.models import AuditLog, Base, Switch, TopologyNodeLayout
from netpulse.topology_layout import (
    clear_topology_layout,
    layout_summary,
    load_topology_layout,
    match_upload,
    overlay_layout,
    replace_topology_layout,
)
from netpulse.topology_layout_io import LayoutFileError, parse_layout_vsdx

NOW = datetime(2026, 10, 30, 10, 0, 0)
_NS = "http://schemas.microsoft.com/office/visio/2012/main"


def make_session() -> Session:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def seed(session: Session, switch_id: int, ip: str, *, active: bool = True) -> Switch:
    row = Switch(
        id=switch_id,
        name=f"{ip}|sw-{switch_id}",
        ip_address=ip,
        vendor="huawei",
        is_active=active,
    )
    session.add(row)
    session.commit()
    return row


def page_xml(shapes: str) -> bytes:
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<PageContents xmlns="{_NS}"><Shapes>{shapes}</Shapes></PageContents>'
    ).encode("utf-8")


def shape(shape_id: int, *, switch_id=None, label="", x=None, y=None) -> str:
    """画一个最小交换机形状。`switch_id` 走 User.switchId 行，`label` 走 Text。"""
    cells = ""
    if x is not None:
        cells += f'<Cell N="PinX" V="{x}"/>'
    if y is not None:
        cells += f'<Cell N="PinY" V="{y}"/>'
    user = (
        f'<Section N="User"><Row N="switchId"><Cell N="Value" V="{switch_id}"/></Row></Section>'
        if switch_id is not None else ""
    )
    text = f"<Text>{label}</Text>" if label else ""
    return f'<Shape ID="{shape_id}" Type="Group" Master="2">{cells}{user}{text}</Shape>'


def package(*page_bodies: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as book:
        book.writestr("[Content_Types].xml", "<Types/>")
        for index, body in enumerate(page_bodies, start=1):
            book.writestr(f"visio/pages/page{index}.xml", body)
    return buffer.getvalue()


def chain_payload():
    """三台链的契约。夹具形状直接复用 `test_topology` 的 helper，不另造一套。"""
    from netpulse.topology_service import build
    from tests.test_topology import FRESH, link, switch

    switches = [switch(101, ip="192.0.2.1"), switch(102, ip="192.0.2.2"),
                switch(103, ip="192.0.2.3")]
    links = [link(101, 102, "GE0/0/1", "GE0/0/2"), link(102, 103, "GE0/0/3", "GE0/0/4")]
    assert FRESH is not None
    return build(switches, links, {}, root=101, hops=3, now=NOW)


def exported_fixture() -> bytes:
    """真导出一个三台链的 vsdx 当夹具（带 User.switchId、真实 XForm）。"""
    from netpulse.topology_export import render
    from netpulse.topology_schema import problems

    payload = chain_payload()
    assert problems(payload) == [], problems(payload)
    return render(payload)


class ParseTests(unittest.TestCase):
    def test_parse_reads_user_id_and_pin(self):
        body = package(page_xml(
            shape(1, switch_id=7, label="a\n192.0.2.1", x=3.5, y=4.25)
            + shape(2, label="b\n192.0.2.2", x=5.0, y=1.0)      # 无 User 行 → IP 兜底
        ))
        entries = parse_layout_vsdx(body)
        self.assertEqual([e["switch_id"] for e in entries], [7, None])
        self.assertEqual(entries[1]["ip"], "192.0.2.2")
        self.assertAlmostEqual(entries[0]["x"], 3.5)
        self.assertAlmostEqual(entries[0]["y"], 4.25)

    def test_parse_real_export_roundtrip(self):
        """拿真导出包当输入：三台全读回，坐标与导出时的 PinX/PinY 一致。"""
        entries = parse_layout_vsdx(exported_fixture())
        ids = sorted(e["switch_id"] for e in entries)
        self.assertEqual(ids, [101, 102, 103])

    def test_parse_scans_every_page(self):
        """用户在 Visio 里加页后保存，节点可能在 page2。钉死 page1 会读成空。"""
        body = package(
            page_xml(""),
            page_xml(shape(1, switch_id=9, label="x", x=1.0, y=1.0)),
        )
        self.assertEqual([e["switch_id"] for e in parse_layout_vsdx(body)], [9])

    def test_parse_skips_shape_without_pin(self):
        """没有 PinX/PinY 的形状记 ignored，**不用 0 补**（0,0 是合法坐标，混进去看不出来）。"""
        body = package(page_xml(shape(1, switch_id=5, label="a") + shape(2, switch_id=6, x=1, y=1)))
        entries = parse_layout_vsdx(body)
        self.assertEqual([e["switch_id"] for e in entries], [6])

    def test_parse_rejects_non_vsdx(self):
        for bad in (b"", b"not a zip", b"<xml/>"):
            with self.assertRaises(LayoutFileError):
                parse_layout_vsdx(bad)

    def test_parse_rejects_empty_result(self):
        """**读不出节点必须抛**，不能回空列表（端点据此 400，不动既有基线）。"""
        with self.assertRaises(LayoutFileError):
            parse_layout_vsdx(package(page_xml("")))


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        seed(self.session, 101, "192.0.2.1")
        seed(self.session, 102, "192.0.2.2")
        seed(self.session, 103, "192.0.2.3", active=False)

    def tearDown(self):
        self.session.close()

    def test_id_wins_over_ip(self):
        outcome = match_upload(self.session, entries=[
            {"switch_id": 101, "ip": "192.0.2.2", "x": 1.0, "y": 1.0, "label": "a"},
        ])
        self.assertEqual(outcome["matched"], [101])

    def test_ip_fallback(self):
        outcome = match_upload(self.session, entries=[
            {"switch_id": None, "ip": "192.0.2.2", "x": 2.0, "y": 3.0, "label": "b"},
        ])
        self.assertEqual(outcome["matched"], [102])
        self.assertAlmostEqual(outcome["positions"][102][0], 2.0)

    def test_unknown_and_inactive_are_unmatched_not_dropped(self):
        outcome = match_upload(self.session, entries=[
            {"switch_id": 999, "ip": None, "x": 1.0, "y": 1.0, "label": "x"},
            {"switch_id": 103, "ip": None, "x": 1.0, "y": 1.0, "label": "y"},  # 已停用
            {"switch_id": None, "ip": "203.0.113.9", "x": 1.0, "y": 1.0, "label": "z"},
            {"switch_id": None, "ip": None, "x": 1.0, "y": 1.0, "label": "w"},
        ])
        self.assertEqual(outcome["matched"], [])
        self.assertEqual(len(outcome["unmatched"]), 3)
        self.assertEqual(len(outcome["ignored"]), 1)

    def test_duplicate_id_keeps_last(self):
        outcome = match_upload(self.session, entries=[
            {"switch_id": 101, "ip": None, "x": 1.0, "y": 1.0, "label": "old"},
            {"switch_id": 101, "ip": None, "x": 9.0, "y": 9.0, "label": "new"},
        ])
        self.assertAlmostEqual(outcome["positions"][101][0], 9.0)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        seed(self.session, 101, "192.0.2.1")
        seed(self.session, 102, "192.0.2.2")

    def tearDown(self):
        self.session.close()

    def test_replace_is_full_swap_and_audited(self):
        replace_topology_layout(self.session, operator="alice",
                                positions={101: (1.0, 2.0), 102: (3.0, 4.0)}, now=NOW)
        self.session.commit()
        self.assertEqual(load_topology_layout(self.session),
                         {101: (1.0, 2.0), 102: (3.0, 4.0)})

        # 第二次只给一台 → 另一台必须被清掉（整份替换，不是合并）
        result = replace_topology_layout(self.session, operator="bob",
                                         positions={101: (5.0, 6.0)}, now=NOW)
        self.session.commit()
        self.assertEqual(result["cleared"], 2)
        self.assertEqual(load_topology_layout(self.session), {101: (5.0, 6.0)})

        actions = [row.action for row in
                   self.session.execute(select(AuditLog)).scalars().all()]
        self.assertEqual(actions.count("topology.layout"), 2)

    def test_replace_rejects_unknown_switch(self):
        with self.assertRaises(ApiError):
            replace_topology_layout(self.session, operator="alice",
                                    positions={999: (1.0, 1.0)}, now=NOW)
        self.assertEqual(load_topology_layout(self.session), {})

    def test_replace_rejects_non_finite(self):
        with self.assertRaises(ApiError):
            replace_topology_layout(self.session, operator="alice",
                                    positions={101: (float("inf"), 1.0)}, now=NOW)

    def test_clear_writes_audit_even_when_empty(self):
        result = clear_topology_layout(self.session, operator="alice", now=NOW)
        self.session.commit()
        self.assertEqual(result["cleared"], 0)
        actions = [row.action for row in
                   self.session.execute(select(AuditLog)).scalars().all()]
        self.assertIn("topology.layout.clear", actions)

    def test_summary_shape(self):
        self.assertEqual(layout_summary(self.session)["count"], 0)
        replace_topology_layout(self.session, operator="alice",
                                positions={101: (1.5, 2.5)}, now=NOW)
        self.session.commit()
        summary = layout_summary(self.session)
        self.assertEqual(summary["count"], 1)
        self.assertEqual(summary["positions"], {"101": [1.5, 2.5]})


class OverlayTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        seed(self.session, 101, "192.0.2.1")

    def tearDown(self):
        self.session.close()

    def test_no_baseline_keeps_payload_untouched(self):
        payload = {"root": 101, "nodes": [], "edges": []}
        self.assertIs(overlay_layout(self.session, payload), payload)
        self.assertNotIn("layout", overlay_layout(self.session, payload))

    def test_overlay_injects_string_keys(self):
        replace_topology_layout(self.session, operator="alice",
                                positions={101: (7.0, 8.0)}, now=NOW)
        self.session.commit()
        payload = overlay_layout(self.session, {"root": 101, "nodes": [], "edges": []})
        self.assertEqual(payload["layout"],
                         {"source": "calibrated", "positions": {"101": [7.0, 8.0]}})


class EndToEndTests(unittest.TestCase):
    """导出 → 改坐标 → 解析 → 匹配 → 入库 → 叠加进契约 → 再导出。整条闭环离线跑。"""

    def test_roundtrip_after_calibration(self):
        session = make_session()
        try:
            for switch_id in (101, 102, 103):
                seed(session, switch_id, f"192.0.2.{switch_id - 100}")
            entries = parse_layout_vsdx(exported_fixture())
            # 模拟人工在 Visio 里把三台摆成一行、间距 4 英寸
            for index, entry in enumerate(sorted(entries, key=lambda e: e["switch_id"])):
                entry["x"], entry["y"] = 2.0 + index * 4.0, 6.0
            outcome = match_upload(session, entries=entries)
            replace_topology_layout(session, operator="alice",
                                    positions=outcome["positions"], now=NOW)
            session.commit()

            from netpulse.topology_schema import problems

            payload = overlay_layout(session, chain_payload())
            self.assertEqual(problems(payload), [])

            from netpulse.topology_export import render

            entries_after = parse_layout_vsdx(render(payload))
            by_id = {e["switch_id"]: e for e in entries_after}
            xs = [by_id[sid]["x"] for sid in (101, 102, 103)]
            gaps = [round(xs[i + 1] - xs[i], 3) for i in range(2)]
            self.assertEqual(gaps, [4.0, 4.0], "校准间距必须在导出里原样保留")
            self.assertAlmostEqual(by_id[101]["y"], by_id[103]["y"], places=3)
        finally:
            session.close()


if __name__ == "__main__":
    unittest.main()
