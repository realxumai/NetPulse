"""引擎复用（2026-11-04，容量第 1 步）：省下来的时间不能是「少读了几列」。

`SnmpEngine()` 实测 635 ms/个，而旁路 19 列 + MAC 阶梯原先**每列各建一个**。
一台设备光建引擎就 12 秒以上，且这 12 秒是纯 Python 构造，在 GIL 下与走表
抢同一个核——19 并发时单台撞上 60 秒超时、旁路列整块被丢。

真机实测（848）19 列 24.84 秒 → 7.11 秒（3.49×），逐列行数与 `completed` 一致。

本文件钉的是「接线」而不是「收益」——收益靠实测，接线只有单测能防回归。
**这几条都会在「引擎没传下去」时立刻变红**：

① `_walk_side` 把**同一个**引擎交给每一列（不是每列新建一个）；
② `MacSource` 的阶梯与桥端口映射列共用同一个引擎；
③ **复用模式下 `walk_column` 不许关闭引擎**——关了，同一轮后续列全废，
   而症状只是「后面几列 0 行 / 超时」，会被当成设备问题查很久；
④ 不接受 `engine=` 的注入式 walk（单测里的假 walk）**不能被打崩**。
"""

import asyncio
import unittest

from netpulse.collect_columns import SIDE_COLUMNS, columns_for_tiers, walk_side_columns
from netpulse.snmp_source import MacSource
from netpulse.snmp_walk import supports_engine, walk_column

CREDENTIALS = {"ip_address": "10.0.0.1", "snmp_version": "2c",
               "community": "public", "snmp_community": "public"}


def _report(rows):
    return (rows, {"completed": True, "stop_reason": "end_of_column",
                   "error": None, "crossed_mid_walk": 0,
                   "requests": 1, "cursors": ["x"]})


class EngineRecordingWalk:
    """记录每次被调用时拿到的引擎对象。"""

    def __init__(self, rows_by_base=None):
        self.engines = []
        self.bases = []
        self.rows_by_base = rows_by_base or {}

    async def __call__(self, credentials, userdata, base, *, method="bulk",
                       row_sink=None, engine=None):
        self.engines.append(engine)
        self.bases.append(base)
        return _report(self.rows_by_base.get(base, []))


class PlainWalk:
    """**不接受 `engine=`** 的假 walk——单测里大量存在这种写法。"""

    def __init__(self):
        self.bases = []

    async def __call__(self, credentials, userdata, base, *, method="bulk",
                       row_sink=None):
        self.bases.append(base)
        return _report([])


class SideColumnsShareEngineTests(unittest.TestCase):
    def test_all_columns_share_one_engine(self):
        """19 列必须拿到同一个引擎对象。"""
        walk = EngineRecordingWalk()
        walk_side_columns(CREDENTIALS, walk_fn=walk, columns=SIDE_COLUMNS)

        self.assertEqual(len(walk.bases), len(SIDE_COLUMNS))   # 一列都没少走
        self.assertTrue(all(e is not None for e in walk.engines),
                        "引擎没有传下去——复用等于没做")
        ids = {id(e) for e in walk.engines}
        self.assertEqual(len(ids), 1,
                         f"每列各自的引擎（{len(ids)} 个），复用没生效")

    def test_tier_columns_also_share(self):
        """降频后只走 T0 三列时同样共用一个。"""
        walk = EngineRecordingWalk()
        columns = columns_for_tiers(("T0",))
        walk_side_columns(CREDENTIALS, walk_fn=walk, columns=columns)
        self.assertTrue(all(e is not None for e in walk.engines),
                        "引擎没有传下去——复用等于没做")
        self.assertEqual({id(e) for e in walk.engines}, {id(walk.engines[0])})

    def test_walk_without_engine_param_still_works(self):
        """注入式假 walk 不接受 `engine=`，不能被塞崩。"""
        walk = PlainWalk()
        blob = walk_side_columns(CREDENTIALS, walk_fn=walk, columns=SIDE_COLUMNS)
        self.assertEqual(len(walk.bases), len(SIDE_COLUMNS))
        self.assertEqual(set(blob), {name for name, _ in SIDE_COLUMNS})


class MacSourceSharesEngineTests(unittest.TestCase):
    def test_ladder_and_bridge_map_share_engine(self):
        """桥端口阶梯 + 映射列共用一个引擎（映射列原本是第 2 个引擎）。"""
        from netpulse.checks import BRIDGE_FDB_PORT
        from netpulse.snmp_source import BRIDGE_BASE_PORT_IFINDEX

        # ①Q-BRIDGE 0 行、②私有表不走（mac_source=snmp）→ 落到 ③BRIDGE。
        rows = {BRIDGE_FDB_PORT: [("1.3.6.1.2.1.17.4.3.1.2.1.2.3.4.5.6", "5")],
                BRIDGE_BASE_PORT_IFINDEX: [("1.3.6.1.2.1.17.1.4.1.2.5", "7")]}
        walk = EngineRecordingWalk(rows_by_base=rows)
        result = MacSource().walk(1, credentials=CREDENTIALS,
                                  mac_source="snmp", walk_fn=walk)

        self.assertEqual(len(result.rows), 1)
        self.assertEqual(result.rows[0]["port_ifindex"], 7)
        self.assertGreaterEqual(len(walk.engines), 2)         # 确实走了映射列
        self.assertTrue(all(e is not None for e in walk.engines),
                        "引擎没有传下去——复用等于没做")
        self.assertEqual(len({id(e) for e in walk.engines}), 1,
                         "阶梯与映射列各自建了引擎")


class WalkColumnOwnershipTests(unittest.TestCase):
    """复用进来的引擎**不归 `walk_column` 关**。"""

    class FakeEngine:
        def __init__(self):
            self.closed = 0

        def close_dispatcher(self):
            self.closed += 1

    @staticmethod
    def _cmd_fns():
        async def bulk(engine, creds, transport, ctx, non_rep, max_rep, objtype, **kw):
            return (None, None, 0, [])       # 空响应 = 正常到头
        return (bulk, bulk)

    def _walk(self, engine):
        return asyncio.run(walk_column(
            CREDENTIALS, object(), "1.3.6.1.2.1.2.2.1.1", method="bulk",
            transport=object(), cmd_fns=self._cmd_fns(), engine=engine))

    def test_shared_engine_is_not_closed(self):
        engine = self.FakeEngine()
        _rows, report = self._walk(engine)
        self.assertTrue(report["completed"])
        self.assertEqual(engine.closed, 0,
                         "walk_column 把关掉了——同一轮后面几列会全部失效")


class SupportsEngineTests(unittest.TestCase):
    def test_signature_detection(self):
        async def with_engine(credentials, userdata, base, *, engine=None):
            pass

        async def without_engine(credentials, userdata, base, *, method="bulk"):
            pass

        async def variadic(credentials, userdata, base, **kwargs):
            pass

        self.assertTrue(supports_engine(with_engine))
        self.assertFalse(supports_engine(without_engine))
        self.assertTrue(supports_engine(variadic), "**kwargs 应当算接受")
        self.assertFalse(supports_engine(object()), "读不到签名时按不传处理")


if __name__ == "__main__":
    unittest.main()
