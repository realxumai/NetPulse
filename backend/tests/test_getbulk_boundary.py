"""**GETBULK 包边界**的回归测试：用夹具的包序列驱动 `walk_column`。

## 为什么这个测试存在

AGENTS.md 把「GETBULK 一个包里混进下一列的 varbind」列为本仓库最高频的坑：
2026-10-13 因为「拿整包最后一个当游标 / 末个不在目标前缀就 break」，
**205 行读成 192 行**，而那与「设备真的少报了 13 条 MAC」在现象上无法区分。

## 它证明不了什么

夹具那四格是**合成**的（`getbulk_boundary_synthetic.json` 的 `caveat` 写着）：
盘上没有任何包级原始响应，包边界信息在落盘时就丢了。
所以这里证明的是**代码走对分支**，**不是设备真会那样回包**。

真机侧的事实另有一处，且**那一处才是实测**：A4 / A4′ 两轮全网 1540 次 walk 里
`crossed_mid_walk` **恒为 0**，即这批固件在 4/1 与 8/1 两种口径下都没有中途跨列。
本测试不替代它，两者不可互相引用为「已验证」。
"""

import asyncio
import json
import unittest
from pathlib import Path

from netpulse.snmp_walk import walk_column

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "backend" / "tests" / "fixtures" / "getbulk_boundary_synthetic.json"


class _VarBind:
    """最小 varbind 替身：`str()` 出 OID（`split_by_column` 就靠这个认列）。"""

    __slots__ = ("_oid", "_value")

    def __init__(self, oid, value):
        self._oid, self._value = oid, value

    def __str__(self):
        return self._oid

    def __iter__(self):
        """真实 varbind 支持 `for oid, value in varbind` 解包，替身必须一样。

        少这一行的话 `walk_column` 会在这里炸 `cannot unpack`——
        而那会让人怀疑产品代码，其实错的是替身。
        """
        return iter((self, self._value))

    def __repr__(self):
        return f"(_VarBind({self._oid!r}, {self._value!r}))"


def _cursor_of(object_type):
    """**取不到游标，也不要取。**

    试过的三条路都走不通（实测，都留在注释里免得下一个人再试一遍）：

    - ``object_type[0].name`` / ``.prettyPrint()`` → `SmiError: not fully initialized`
      （未 resolve 的 `ObjectIdentity` 一律拒绝访问）；
    - ``object_type[0]._ObjectIdentity__oid`` → 连 ``__getitem__`` 都进不去；
    - ``object_type._ObjectType__args[0]._ObjectIdentity__oid`` → **拿到的是空元组**。

    所以游标由 `walk_column` 自己记进 `report["cursors"]`（它手上有那个局部变量）。
    这也顺带给了生产侧诊断能力：**越列的游标能被直接看到，而不是只能从行数反推。**
    """
    raise AssertionError("本测试不解析 pysnmp 内部对象，请改读 report['cursors']")


class _FakeTransport:

    def __init__(self, packets):
        self.packets = list(packets)
        self.cursors = []

    def take(self, cursor):
        self.cursors.append(cursor)
        return self.packets.pop(0) if self.packets else []


def _drive(case, base):
    """用注入点驱动一次完整的 walk_column。"""
    transport = _FakeTransport(case["packets"])

    async def fake_bulk(_engine, _creds, _tp, _ctx, _non_reps, _reps, oid_obj, **_kw):
        # **游标从 `oid_obj` 里取不到**（见 `_cursor_of` 的三条实测记录），
        # 所以按调用顺序发夹具里的包，真正的游标由 walk_column 记进 report。
        packet = transport.packets.pop(0) if transport.packets else []
        return None, None, None, [_VarBind(vb["oid"], vb["value"]) for vb in packet]

    async def fake_next(*_args, **_kw):
        raise AssertionError(f"本夹具是 GETBULK 口径，不该走 next：{case['name']}")

    rows, report = asyncio.run(walk_column(
        {"ip_address": "198.51.100.1"}, None, base,
        method="bulk", transport=object(), cmd_fns=(fake_bulk, fake_next)))
    return rows, report, report["cursors"]


class GetbulkBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FIXTURE, encoding="utf-8") as handle:
            cls.fx = json.load(handle)
        cls.base = cls.fx["oid_base"]
        cls.total = cls.fx["cases"][0]["expect_rows"]
        cls.cases = {case["name"]: case for case in cls.fx["cases"]}

    def _check(self, name):
        case = self.cases[name]
        rows, report, sent = _drive(case, self.base)
        self.assertEqual(len(rows), case["expect_rows"],
                         f"{name}: 行数不符（这就是「丢行的老形状」）")
        self.assertEqual(report["completed"], case["expect_completed"])
        self.assertEqual(report["crossed_mid_walk"], case["expect_crossed_mid"],
                         f"{name}: crossed_mid_walk 不符")
        # **游标必须落在目标列内**：拿整包最后一个 varbind 当游标，下一包就从
        # 别的列起步，「跨列」于是表现为「少读几行」而不是被记下来。
        for cursor in sent:
            self.assertTrue(cursor.startswith(self.base),
                            f"{name}: 游标跑到别的列去了 {cursor}")
        return rows, report

    def test_clean_walks_every_row(self):
        rows, report = self._check("clean")
        self.assertEqual(report["stop_reason"], "end_of_column")
        self.assertEqual(len(rows), self.total)

    def test_tail_crossing_is_not_counted_as_mid_cross(self):
        """表尾越界是 RFC 3416 §4.2.3 的**正常**行为，不该计入 `crossed_mid_walk`。

        把它算进去，这个指标恒 ≥1、携带不了任何信息——上一版就是这么废掉的，
        还因为「所有样本都出现了 X」把客户端的 bug 写成设备的缺陷。
        """
        rows, _report = self._check("cross_at_tail")
        self.assertEqual(len(rows), self.total, "表尾越界不该吃掉整表")

    def test_mid_crossing_is_reported_once(self):
        """中途越列、下一包又回到本列：这才是该记的一次（**不是包数**）。"""
        _rows, report = self._check("cross_mid_then_back")
        self.assertEqual(report["crossed_mid_walk"], 1)

    def test_two_separate_mid_crossings_are_two_events(self):
        """复位之后必须能重新置位：两次独立越列各记 1，不许退化成全局布尔。"""
        _rows, report = self._check("cross_mid_twice")
        self.assertEqual(report["crossed_mid_walk"], 2)

    def test_packet_without_target_column_ends_the_walk(self):
        """整包没有目标列 → 判到头。

        **注意 `completed` 仍是 True 而行数少了整包**——这正是
        「残表与整表在返回值上长得一样」那一格，也是最危险的一格。
        """
        rows, report = self._check("target_absent_in_packet")
        self.assertLess(len(rows), self.total)
        self.assertTrue(report["completed"])

    def test_row_sink_receives_the_same_rows_as_the_return_value(self):
        """`row_sink`（2026-10-16 新增）必须和返回值同行数、同顺序。

        它是落无损证据的唯一出口；一旦两者的行不一致，
        夹具就会记下与 walk 实际读到的不同的东西。
        """
        case = self.cases["cross_at_tail"]
        captured: list[tuple[str, object]] = []
        transport = _FakeTransport(case["packets"])

        async def bulk(_engine, _creds, _tp, _ctx, _n, _r, oid_obj, **_kw):
            packet = transport.packets.pop(0) if transport.packets else []
            return None, None, None, [_VarBind(vb["oid"], vb["value"]) for vb in packet]

        rows, _report = asyncio.run(walk_column(
            {"ip_address": "198.51.100.1"}, None, self.base, method="bulk",
            transport=object(), cmd_fns=(bulk, None),
            row_sink=lambda oid, value: captured.append((oid, value))))
        self.assertEqual([oid for oid, _ in captured], [oid for oid, _ in rows])
        self.assertEqual(len(captured), case["expect_rows"])

    def test_fixture_is_synthetic_and_says_so(self):
        """**合成**这件事必须留在数据里，不能靠嘴说。"""
        self.assertEqual(self.fx["source"]["kind"], "synthetic")
        self.assertIn("合成", self.fx["caveat"])
        self.assertIn("不证明设备真会那样回包", self.fx["caveat"])

    def test_sibling_column_is_a_different_larger_column(self):
        """掺进去的「相邻列」必须真在目标列之外、且 OID 更大
        （GETBULK 按 OID 序返回），否则这四格验不到任何东西。"""
        sibling = self.fx["sibling_base"]
        self.assertFalse(sibling.startswith(self.base + "."))
        self.assertGreater(sibling, self.base)

    def test_every_case_has_a_non_empty_packet_sequence(self):
        """空包序列会让这四格全部「通过」而什么都没验到——0 行/空改动都不报错。"""
        for name, case in self.cases.items():
            self.assertTrue(case["packets"], f"{name}: 没有包")
            self.assertTrue(any(case["packets"]), f"{name}: 包全是空的")


if __name__ == "__main__":
    unittest.main()