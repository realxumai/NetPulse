"""列表服务端分页与排序（2026-11-23 列表口径统一）。**sqlite 内存库，不连达梦。**

覆盖：`page_devices` / `page_events` 的 total、排序白名单（非法列 400）、
IP 数值序、筛选；`list_audits` 的 500 钳位与排序；`list_block_records(with_total)`；
`list_config_backups` 的分页与 total；`trap_events.query` 的排序白名单。

真库上的索引生效与否不在这里验（与 `test_timeline.py` 同一口径）。
"""

import unittest
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse import trap_events
from netpulse.block_records import list_block_records
from netpulse.errors import ApiError
from netpulse.models import (
    AuditLog, Base, BlockRecord, ConfigBackup, DetectionEvent, DeviceLedger,
    Switch, TrapEvent,
)
from netpulse.services import AUDIT_MAX_LIMIT, list_audits, list_config_backups, \
    page_devices, page_events

T0 = datetime(2026, 11, 20, 8, 0, 0)


class _Base(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        self.session.add(Switch(id=7, name="sw-7", ip_address="10.0.0.7",
                                vendor="huawei", is_active=True))
        self.session.commit()


class DevicePagingTests(_Base):
    def setUp(self):
        super().setUp()
        rows = [
            ("aa:bb:cc:dd:ee:01", "10.0.0.11", "online", 0, T0 + timedelta(seconds=3)),
            ("aa:bb:cc:dd:ee:02", "10.0.0.5", "offline", 9, T0 + timedelta(seconds=2)),
            ("aa:bb:cc:dd:ee:03", "10.0.0.2", "online", 0, T0 + timedelta(seconds=1)),
            ("aa:bb:cc:dd:ee:04", "10.0.0.10", "online", 1, T0),
        ]
        for mac, ip, status, miss, seen in rows:
            self.session.add(DeviceLedger(
                mac_address=mac, ip_address=ip, status=status, miss_rounds=miss,
                current_switch_id=7, current_port_name="GE0/0/8", last_seen=seen))
        self.session.commit()

    def test_total_is_full_filtered_count_not_page_size(self):
        items, total = page_devices(self.session, limit=2, offset=0)
        self.assertEqual(len(items), 2)
        self.assertEqual(total, 4)

    def test_offset_slices_after_ordering(self):
        first, total = page_devices(self.session, limit=2, offset=0,
                                    sort="last_seen", order="ascending")
        second, _ = page_devices(self.session, limit=2, offset=2,
                                 sort="last_seen", order="ascending")
        self.assertEqual(total, 4)
        self.assertEqual([row["mac_address"] for row in first + second],
                         ["aa:bb:cc:dd:ee:04", "aa:bb:cc:dd:ee:03",
                          "aa:bb:cc:dd:ee:02", "aa:bb:cc:dd:ee:01"])

    def test_ip_sort_is_numeric_by_segment(self):
        # 字符串序会把 .11 排到 .5 前面；按段数值比才是运维要的「按 IP 找邻居」。
        items, _ = page_devices(self.session, limit=10, sort="ip_address",
                                order="ascending")
        self.assertEqual([row["ip_address"] for row in items],
                         ["10.0.0.2", "10.0.0.5", "10.0.0.10", "10.0.0.11"])

    def test_query_and_status_filters_affect_total(self):
        items, total = page_devices(self.session, query="10.0.0.1",
                                    status="online")
        self.assertEqual(total, 2)          # .10 与 .11 都是 online
        self.assertEqual({row["ip_address"] for row in items},
                         {"10.0.0.10", "10.0.0.11"})

    def test_unknown_sort_column_raises_400(self):
        with self.assertRaises(ApiError) as ctx:
            page_devices(self.session, sort="password")
        self.assertEqual(ctx.exception.status, 400)


class EventPagingTests(_Base):
    def setUp(self):
        super().setUp()
        for index, (kind, severity) in enumerate([
            ("unauthorized", "warning"), ("disappear", "info"),
            ("unauthorized", "critical"),
        ]):
            self.session.add(DetectionEvent(
                event_type=kind, severity=severity, mac_address="aa:bb:cc:dd:ee:01",
                port_name="GE0/0/8", created_at=T0 + timedelta(minutes=index)))
        self.session.commit()

    def test_default_order_is_newest_first(self):
        items, total = page_events(self.session)
        self.assertEqual(total, 3)
        self.assertEqual(items[0]["event_type"], "unauthorized")
        self.assertEqual(items[0]["created_at"], "2026-11-20T08:02:00Z")

    def test_event_type_filter_and_sort(self):
        items, total = page_events(self.session, event_type="unauthorized",
                                   sort="severity", order="ascending")
        self.assertEqual(total, 2)
        self.assertEqual([row["severity"] for row in items], ["critical", "warning"])

    def test_unknown_sort_column_raises_400(self):
        with self.assertRaises(ApiError):
            page_events(self.session, sort="detail")

    def test_since_window_limits_total(self):
        """2026-11-23：时间窗是计数可用的前提（现场 847 万行，全表 COUNT 约 10 秒）。"""
        items, total = page_events(self.session, since=T0 + timedelta(minutes=1))
        self.assertEqual(total, 2)          # 只留下 T0+1 与 T0+2 两条
        self.assertEqual(items[0]["created_at"], "2026-11-20T08:02:00Z")


class EventSerializationTests(_Base):
    """告警行序列化契约（2026-11-24 字段链路 P1）。

    钉住**键集合**而不是逐键抽查：这一页的毛病就是「表里有列、接口不给键」，
    漏一个键界面上就少一列，而且没有任何报错。新增键时改这里 = 显式决策。
    """

    KEYS = {
        "id", "event_type", "mac_address", "ip_address", "ip_source",
        "switch_id", "port_ifindex", "port_name", "port_role",
        "source_channel", "severity", "handled", "detail", "created_at",
        # 端点层补的两个派生键（`switch_brief_map`），这里先按服务层口径断言不含；
        # 端点层由 test/2026-11-24-events-page-plan/verify_events_api.py 真走 ASGI 验。
    }

    def setUp(self):
        super().setUp()
        self.session.add(DetectionEvent(
            event_type="ip_mac_conflict", mac_address="aa:bb:cc:dd:ee:09",
            ip_address="10.0.0.9", switch_id=7, port_ifindex=8,
            port_name="GE0/0/8", port_role="user", source_channel="collect",
            severity="warning", handled=False, created_at=T0))
        # 无归属行：switch_id / ip_address 全空，必须**照常返回**，不能因为
        # join 不到设备就把它筛掉（trap 侧同一口径）。
        self.session.add(DetectionEvent(
            event_type="offline", mac_address="aa:bb:cc:dd:ee:0a",
            source_channel="collect", severity="info", created_at=T0))
        self.session.commit()

    def test_items_key_set_is_the_contract(self):
        items, total = page_events(self.session)
        self.assertEqual(total, 2)
        self.assertEqual(set(items[0].keys()), self.KEYS)
        self.assertEqual(set(items[1].keys()), self.KEYS)

    def test_columns_are_passed_through_not_invented(self):
        items, _ = page_events(self.session, event_type="ip_mac_conflict")
        row = items[0]
        self.assertEqual(row["ip_address"], "10.0.0.9")
        self.assertEqual(row["source_channel"], "collect")
        self.assertIs(row["handled"], False)
        # 没有写入点的列如实为 None，不补默认值
        self.assertIsNone(row["ip_source"])

    def test_row_without_switch_survives(self):
        items, _ = page_events(self.session, event_type="offline")
        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0]["switch_id"])
        self.assertIsNone(items[0]["ip_address"])


class EventLocatedFilterTests(_Base):
    """`located` 过滤（2026-11-24 告警页信噪比）。

    现场实测近 24h 131527 行里只有 4857 行（3.7%）带交换机：`uplink_only` /
    `multi_port_same_switch` **本来就没有位置**（`settlement` 的 `place is None`
    分支），按时间倒序会把能定位的告警整页挤掉（26:1）。界面默认 `located=True`，
    「未定位」单列一档。

    **三种取值都要测**（`True` / `False` / `None`）：少测一个就会出现
    「勾了开关还是空」或「默认根本没过滤」这类静默失效，两种都不会报错。
    """

    def setUp(self):
        super().setUp()
        self.session.add(DetectionEvent(
            event_type="unauthorized", mac_address="aa:00:00:00:00:01",
            switch_id=7, port_ifindex=3, port_name="GE0/0/3", port_role="user",
            source_channel="collect", severity="warning", created_at=T0))
        for index in range(3):
            self.session.add(DetectionEvent(
                event_type="uplink_only", mac_address=f"aa:00:00:00:01:0{index}",
                source_channel="collect", severity="warning",
                detail="uplink_only", created_at=T0 + timedelta(seconds=index)))
        self.session.commit()

    def test_located_true_keeps_only_rows_with_switch(self):
        items, total = page_events(self.session, located=True)
        self.assertEqual(total, 1)
        self.assertEqual([row["switch_id"] for row in items], [7])
        self.assertEqual(items[0]["port_name"], "GE0/0/3")

    def test_located_false_is_the_unlocated_tier(self):
        items, total = page_events(self.session, located=False)
        self.assertEqual(total, 3)
        self.assertTrue(all(row["switch_id"] is None for row in items))
        # detail 正是前端 `unlocatedHint` 的判据，这里钉住它不会被写成别的东西
        self.assertTrue(all(row["detail"] == "uplink_only" for row in items))

    def test_located_none_does_not_filter(self):
        # 不带 `located` = 不过滤（端点缺省值），**不是**默认只给可定位的：
        # 只给可定位会把「总数」也算错，`total` 与筛选条件必须同源。
        _, total = page_events(self.session)
        self.assertEqual(total, 4)

    def test_located_composes_with_time_window(self):
        # 与 since/until 是叠加不是替换：界面这两个条件一直同时带。
        _, total = page_events(self.session, located=True,
                               since=T0 - timedelta(hours=1))
        self.assertEqual(total, 1)


class AuditPagingTests(_Base):
    def test_limit_can_go_to_500(self):
        # 2026-11-23 之前钳在 200：界面上「选了 500 只回来 200」。
        self.assertEqual(AUDIT_MAX_LIMIT, 500)
        for index in range(250):
            self.session.add(AuditLog(username="admin", action="x",
                                      created_at=T0 + timedelta(seconds=index)))
        self.session.commit()
        items, total = list_audits(self.session, limit=9999, offset=0)
        self.assertEqual(total, 250)
        self.assertEqual(len(items), 250)

    def test_sort_whitelist_and_bad_column(self):
        self.session.add(AuditLog(username="b", action="x", created_at=T0))
        self.session.add(AuditLog(username="a", action="x", created_at=T0))
        self.session.commit()
        items, _ = list_audits(self.session, sort="username", order="ascending")
        self.assertEqual([row["username"] for row in items], ["a", "b"])
        with self.assertRaises(ApiError):
            list_audits(self.session, sort="detail")


class BlockTotalTests(_Base):
    def test_with_total_counts_filtered_set(self):
        for index in range(3):
            self.session.add(BlockRecord(
                switch_id=7, port_ifindex=8 + index, port_name=f"GE0/0/{8 + index}",
                mac_address="aa:bb:cc:dd:ee:01", action_taken="shutdown",
                result="success", operator="system:enforce", created_at=T0,
                released=(index == 0)))
        self.session.commit()
        items, total = list_block_records(self.session, released=False, limit=1,
                                          offset=0, with_total=True)
        self.assertEqual(total, 2)
        self.assertEqual(len(items), 1)
        # 缺省仍是裸列表（老调用方与单测不受影响）。
        self.assertIsInstance(list_block_records(self.session, limit=1), list)


class BackupPagingTests(_Base):
    def test_paging_and_total(self):
        for index in range(5):
            self.session.add(ConfigBackup(
                switch_id=7, content="sysname sw", size_bytes=index, checksum="c",
                created_at=T0 + timedelta(minutes=index)))
        self.session.commit()
        items, total = list_config_backups(self.session, 7, limit=2, offset=1,
                                           with_total=True)
        self.assertEqual(total, 5)
        self.assertEqual(len(items), 2)
        # 默认 id 倒序：offset=1 跳过最新的那一份。
        self.assertEqual(items[0]["id"], 4)


class TrapSortTests(_Base):
    def test_sort_whitelist_and_bad_column(self):
        for index in range(3):
            self.session.add(TrapEvent(
                source_ip=f"10.0.0.{index + 1}", event_type="link_up",
                outcome="accepted", received_at=T0 + timedelta(seconds=index)))
        self.session.commit()
        rows, total = trap_events.query(self.session, sort="source_ip",
                                        order="ascending")
        self.assertEqual(total, 3)
        self.assertEqual([row.source_ip for row in rows],
                         ["10.0.0.1", "10.0.0.2", "10.0.0.3"])
        with self.assertRaises(ApiError):
            trap_events.query(self.session, sort="payload")


if __name__ == "__main__":
    unittest.main()