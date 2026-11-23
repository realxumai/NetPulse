"""时区统一（T1/T2/T5，2026-11-05）：**钉机制，不钉值**。

为什么不能断言「插一行、`updated_at` 等于 UTC 现在」：单元测试建库用的是
`Base.metadata.create_all(sqlite://)`，而 **sqlite 的 `CURRENT_TIMESTAMP` 本身就是 UTC**
（本次实测：sqlite 给 `01:47`，本机本地 `09:47`）。也就是说，这个 bug 在本机单测里
**改前改后都是绿的**——值类断言等于没测。

所以这里的断言全部指向「机制」：
- 数据库不再是时间来源（没有 `server_default`）；
- `default` / `onupdate` 传的是**函数对象**（`callable(arg) is True`）——带括号会在
  类定义期求值一次，把全表时间冻结在进程启动那一刻（见方案 R-1）；
- 源码里不许再出现 `func.now()` / `.isoformat()` / 第二份 `%Y-%m-%dT%H:%M:%SZ`。

改回任意一条，本文件必须变红。
"""

import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import DateTime, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse import db
from netpulse.errors import ApiError
from netpulse.httpapi import parse_moment, time_window
from netpulse.models import Base, Switch, TopologyNodeLayout
from netpulse.topology_layout import layout_summary

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent

#: models.py 里挂了时间默认值的 8 列（T1 的完整名单，少一列就红）。
EXPECTED_DEFAULT_COLUMNS = {
    ("users", "created_at"),
    ("credential_profiles", "created_at"),
    ("credential_profiles", "updated_at"),
    ("switches", "created_at"),
    ("switches", "updated_at"),
    ("switch_status", "updated_at"),
    ("alert_channels", "created_at"),
    ("topology_node_layout", "updated_at"),
    # 第 30 张表（2026-11-06）。两列都由 Python 写 UTC：
    # `received_at` 是报文到达时刻（不是写入时刻），`created_at` 与它分开——
    # 缓冲批量写会让两者差最多 1 秒，合成一列就再也分不出「延迟」与「时钟」。
    ("trap_events", "received_at"),
    ("trap_events", "created_at"),
    # 第 31 张表（2026-11-08，§30.6 配置模板库）。种子导入与人工修订都走
    # Python 侧 UTC；DDL 里的 DB 侧默认只是非应用写入的兜底。
    ("config_templates", "created_at"),
    ("config_templates", "updated_at"),
    # 阶段 2 隔离看护表（2026-11-19，sql/dm8/026）。两列都由 Python 写 UTC；
    # 扫描位 `last_seen/updated_at` 必须与 `created_at` 同口径，否则「连续 N 次」
    # 的时间窗口会按会话时区偏移。
    ("isolate_watch", "created_at"),
    ("isolate_watch", "updated_at"),
}


def _unwrap(arg):
    """SQLAlchemy 把零参 callable 包成 `utcnow(ctx)` 形状，身份要穿透 `__wrapped__`。"""
    return getattr(arg, "__wrapped__", arg)


class ModelDefaultTests(unittest.TestCase):
    """数据库不许再当时间来源。"""

    def test_no_datetime_column_has_server_default(self):
        offenders = [
            f"{table.name}.{column.name}"
            for table in Base.metadata.tables.values()
            for column in table.columns
            if isinstance(column.type, DateTime) and column.server_default is not None
        ]
        self.assertEqual(offenders, [], "DateTime 列不许再带 server_default（那是库的时区）")

    def test_all_time_defaults_are_callables(self):
        """`default=utcnow`（函数对象）而不是 `default=utcnow()`（常量）。

        带括号时 `default.arg` 是 datetime 实例，`callable()` 为 False 且每次 INSERT
        拿到同一个时刻——比时区错得更离谱，所以这条单独钉。

        **身份要比 `__wrapped__`**：SQLAlchemy 会把零参 callable 包成接受 `ctx` 的
        包装函数（`functools.wraps` 保留名字，但 code 对象不同），直接 `is` 比原函数
        永远为假。
        """
        seen = set()
        for table in Base.metadata.tables.values():
            for column in table.columns:
                if not isinstance(column.type, DateTime) or column.default is None:
                    continue
                seen.add((table.name, column.name))
                self.assertTrue(
                    callable(column.default.arg),
                    f"{table.name}.{column.name}: default 必须是函数对象，不能带括号",
                )
                self.assertIs(_unwrap(column.default.arg), db.utcnow,
                              f"{table.name}.{column.name}: default 应为 db.utcnow")
                if column.onupdate is not None:
                    self.assertTrue(
                        callable(column.onupdate.arg),
                        f"{table.name}.{column.name}: onupdate 必须是函数对象",
                    )
                    self.assertIs(_unwrap(column.onupdate.arg), db.utcnow,
                                  f"{table.name}.{column.name}: onupdate 应为 db.utcnow")
        self.assertEqual(seen, EXPECTED_DEFAULT_COLUMNS, "时间默认值名单变了，先回想是不是漏了")

    def test_models_source_has_no_func_now(self):
        """文本层再钉一次：防有人把 `_now()` 换个名字加回来。

        **先剥注释再查**——否则注释里解释「不许用 func.now()」会把断言喂饱
        （2026-10-26 `port-shutdown` 假绿的同类教训）。
        """
        code = "\n".join(
            line for line in (BACKEND / "netpulse" / "models.py").read_text().splitlines()
            if not line.lstrip().startswith("#")
        )
        self.assertNotIn("func.now()", code)
        self.assertNotIn("server_default", code)


class IsoContractTests(unittest.TestCase):
    """跨线时间串的唯一出口。"""

    def test_none_passes_through(self):
        self.assertIsNone(db.iso(None))

    def test_naive_is_treated_as_utc(self):
        self.assertEqual(db.iso(datetime(2026, 1, 1, 0, 0, 0)), "2026-01-01T00:00:00Z")

    def test_aware_is_converted_to_utc(self):
        """`+08:00` 的墙上钟 00:00 就是 UTC 前一天 16:00。

        注意：**不是**原样补个 Z（那会把东八区的钟点当 UTC，错 8 小时）。
        """
        moment = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone(timedelta(hours=8)))
        self.assertEqual(db.iso(moment), "2025-12-31T16:00:00Z")

    def test_z_input_round_trips(self):
        moment = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(db.iso(moment), "2026-01-01T00:00:00Z")

    def test_only_one_implementation_in_tree(self):
        """`.isoformat()` 归零；`%Y-%m-%dT%H:%M:%SZ` 只许出现在 `db.py`。"""
        offenders = []
        for path in sorted((BACKEND / "netpulse").glob("*.py")):
            source = path.read_text()
            if ".isoformat()" in source:
                offenders.append(f"{path.name}: isoformat()")
            if "%Y-%m-%dT%H:%M:%SZ" in source and path.name != "db.py":
                offenders.append(f"{path.name}: strftime 字面量")
        self.assertEqual(offenders, [], "时间串不许有第二份实现")


class InboundTimeTests(unittest.TestCase):
    """T5：入站时间按 UTC 解释，混用形式不再 500。"""

    NOW = datetime(2026, 11, 5, 3, 0, 0)      # naive UTC，与 `clock()` 同形态

    def test_naive_input_is_utc(self):
        self.assertEqual(parse_moment("2026-11-05T09:00", self.NOW),
                         datetime(2026, 11, 5, 9, 0, tzinfo=timezone.utc))

    def test_offset_input_is_converted(self):
        self.assertEqual(parse_moment("2026-11-05T17:00+08:00", self.NOW),
                         datetime(2026, 11, 5, 9, 0, tzinfo=timezone.utc))

    def test_default_is_normalised_too(self):
        """`clock()` 给的是 naive；默认值不归一，照样会与带 Z 的一端混用。"""
        self.assertEqual(parse_moment(None, self.NOW),
                         datetime(2026, 11, 5, 3, 0, tzinfo=timezone.utc))

    def test_mixed_forms_do_not_raise_and_share_the_window(self):
        """回归钉子：修之前 `end <= start` 抛 TypeError（端点 500）而不是 400。"""
        mixed = time_window("2026-11-05T09:00", "2026-11-05T17:00Z", now=self.NOW)
        explicit = time_window("2026-11-05T09:00Z", "2026-11-05T17:00Z", now=self.NOW)
        self.assertEqual(mixed, explicit)

    def test_reversed_window_is_400(self):
        with self.assertRaises(ApiError) as caught:
            time_window("2026-11-05T17:00", None, now=self.NOW)
        self.assertEqual(caught.exception.status, 400)


class SerialisationEndToEndTests(unittest.TestCase):
    """`topology_layout` 是「存 CST + 不带 Z」两个错误互相抵消的那一处，单独钉。"""

    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(self.session.close)

    def test_layout_summary_updated_at_ends_with_z(self):
        switch = Switch(name="sw-1", ip_address="10.0.0.1", vendor="huawei")
        self.session.add(switch)
        self.session.flush()
        self.session.add(TopologyNodeLayout(switch_id=switch.id, x_in=1.5, y_in=2.5,
                                            updated_by="tester"))
        self.session.commit()
        summary = layout_summary(self.session)
        self.assertTrue(summary["updated_at"].endswith("Z"), summary["updated_at"])
        self.assertRegex(summary["updated_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class DdlDefaultTests(unittest.TestCase):
    """T3：建表脚本不许再写库侧的 `DEFAULT CURRENT_TIMESTAMP`。"""

    def test_sql_scripts_have_no_local_default(self):
        """剥掉 `--` 注释再查：注释里解释「不许用 DEFAULT CURRENT_TIMESTAMP」会喂饱断言。"""
        offenders = []
        for path in sorted((REPO / "sql" / "dm8").glob("*.sql")):
            for lineno, line in enumerate(path.read_text().splitlines(), 1):
                code = line.split("--", 1)[0]
                if re.search(r"DEFAULT\s+CURRENT_TIMESTAMP", code, re.I):
                    offenders.append(f"{path.name}:{lineno}")
        self.assertEqual(offenders, [], "新建库的列默认值必须是 UTC 表达式")


if __name__ == "__main__":
    unittest.main()
