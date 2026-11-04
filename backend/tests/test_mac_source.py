"""`MacSource.walk` 的判据。数据全部来自 `backend/tests/fixtures/` 的**真机证据**。

## 为什么这些用例是这个形状

夹具不是随手造的，每一格对应一次真事故或一条实测事实：

| 夹具 | 守住什么 |
|---|---|
| `partial_walk.json` | **残表三种成因都当失败**，且**不退到下一级** |
| `illegal_mac.json` | **8 条坏索引全跳过**，且**其余行照常进账** |
| `l2mam_2011_full.json` | 9 段解码；`l2mam_v600_8seg.json` 守 8 段 |
| `port_map_columns.json` | 桥端口 → ifIndex 映射，含**一份错标样本** |

## walk 用注入，不用假 pysnmp

`walk_fn` 与 `walk_column` **同签名**，测试注入假的。
**不在测试里伪造 pysnmp 模块**——那会让「模块形态对不对」这件事
在两层假象里失真（`test_rules.py` 里那种替身只适合测 `walk_column` 自己）。

## 判据落在「会不会出错」上，不落在「调了几次」上

每条用例的失败模式都是**静默丢数据**：多读少了、退到下一级掩盖问题、
坏索引让整轮失败、映射查不到就悄悄丢那部分 MAC。
"""

import json
import unittest
from pathlib import Path

from netpulse.checks import BRIDGE_FDB_PORT, QBRIDGE_FDB_PORT
from netpulse.snmp_source import (
    BRIDGE_BASE_PORT_IFINDEX,
    CollectionFailed,
    CollectionNotReady,
    MacSource,
    cli_fallback,
    decode_bridge_index,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "backend" / "tests" / "fixtures"
L2MAM_2011 = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4"


def load(name: str) -> dict:
    with open(FIXTURES / f"{name}.json", encoding="utf-8") as handle:
        return json.load(handle)


def full(base: str, tail: str, value) -> str:
    """把索引尾段拼成 `walk_column` 会返回的**完整 OID**。

    第一版我手写 rows 时只给了尾段（`"0.13.129.13.25.180"`），
    于是 `walk` 里的 `oid.startswith(base + ".")` 判否、tail 取空、
    每一行都被记成 skipped——**表现是「读到表了但一行没有」，不报错**。
    `walk_column` 返回的确实是完整 OID，所以替身必须给完整 OID。
    """
    return f"{base}.{tail}"


def fake_walk(script: dict):
    """按列基址返回预设的 `(rows, report)`。`script` 的键是列基址。

    **未列出的列一律返回「0 行、走完了」**——模拟真实设备上「这棵子树没实装」，
    好让阶梯的回退路径也能被测到。
    """
    calls: list[str] = []

    async def walk_fn(credentials, userdata, base, *, method="bulk"):
        calls.append(base)
        entry = script.get(base)
        if entry is None:
            return [], {"completed": True, "stop_reason": "end_of_column",
                        "error": None, "seconds": 0.1}
        if isinstance(entry, tuple):          # (rows, report)
            rows, report = entry
        else:
            rows, report = entry, {"completed": True, "stop_reason": "end_of_column",
                                   "error": None, "seconds": 0.1}
        report.setdefault("completed", True)
        report.setdefault("stop_reason", "end_of_column")
        report.setdefault("error", None)
        report.setdefault("seconds", 0.1)
        return rows, report

    walk_fn.calls = calls
    return walk_fn


def l2mam_rows_from_fixture(fixture_name: str, take: int | None = None):
    """把夹具里的 `{"oid","value","mac","vlan"}` 还原成 walk 会返回的 `[(oid, value)]`。

    夹具存的是**已解码**的行（含 `mac`），而 `walk_column` 返回的是**未解码**的
    `(oid, value)`；这里把 OID 与值取回来，让被测代码自己走一遍解码——
    **直接喂 `mac` 字段就等于替实现做了它该做的事**。
    """
    rows = []
    for row in load(fixture_name)["rows"]:
        rows.append((row["oid"], str(row["value"])))
        if take and len(rows) >= take:
            break
    return rows


# 真机实测的索引尾段（`dot1dTpFdbPort`，2026-10-16 在 406 / 820 / 405 上逐值对拍，
# 三台段数分布都是「全是 6 段」，且与私有表解出的 MAC 342/342、266/266、332/332 全对上）。
#
# **这 12 条是从 `test/2026-10-15-56813-sampling/raw/` 现场生成的，不是手抄的**——
# 手抄过一次，把 820 的尾段 `0.15.14.0.33.212` 配成了 406 的 MAC
# （`00:0f:0e:00:22:58` 其实来自 820 的 `0.15.14.0.34.88`），测试当场判红。
# **与 `build_fixtures.py` 给 getbulk 夹具加的「期望值从 packets 现算对拍」是同一条纪律。**
REAL_BRIDGE_TAILS = (
    ("0.13.129.13.25.180", "00:0d:81:0d:19:b4"),     # 406
    ("0.13.129.13.87.231", "00:0d:81:0d:57:e7"),     # 406
    ("0.13.129.13.91.177", "00:0d:81:0d:5b:b1"),     # 406
    ("0.13.129.13.91.183", "00:0d:81:0d:5b:b7"),     # 406
    ("0.15.14.0.33.212", "00:0f:0e:00:21:d4"),      # 820
    ("0.15.14.0.33.255", "00:0f:0e:00:21:ff"),      # 820
    ("0.15.14.0.34.88", "00:0f:0e:00:22:58"),       # 820
    ("0.18.49.178.198.240", "00:12:31:b2:c6:f0"),    # 820
    ("0.14.198.157.9.183", "00:0e:c6:9d:09:b7"),     # 405
    ("0.18.49.178.208.108", "00:12:31:b2:d0:6c"),    # 405
    ("0.18.49.178.214.232", "00:12:31:b2:d6:e8"),    # 405
    ("0.18.49.178.215.100", "00:12:31:b2:d7:64"),    # 405
)


CREDS = {"ip_address": "198.51.100.1", "snmp_version": "v2c", "community": "x"}


class WalkTierTests(unittest.TestCase):
    """阶梯：只按 `mac_source` 指的那一列走，不重走别的。"""

    def test_l2mam_tier_returns_decoded_rows(self):
        rows = l2mam_rows_from_fixture("l2mam_2011_full", take=5)
        result = MacSource().walk(1, credentials=CREDS, mac_source="snmp_l2mam",
                                  walk_fn=fake_walk({L2MAM_2011: rows}))
        self.assertEqual(len(result.rows), 5)
        self.assertEqual(result.tier, "② 私有 L2MAM")
        self.assertEqual(result.column, L2MAM_2011)
        first = result.rows[0]
        self.assertRegex(first["mac"], r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")
        self.assertIsInstance(first["port_ifindex"], int)

    def test_l2mam_does_not_read_the_bridge_mapping_column(self):
        """私有表的 `hwDynFdbPort` **值本来就是 ifIndex**，多读一列是白花钱。

        这也是 §2.5 容量口径里「`snmp_l2mam` **不读**映射列」的由来，
        而 `measure_fleet_t_snmp.py` 恰恰多读了那一列——那次样本因此偏保守。
        """
        walker = fake_walk({L2MAM_2011: l2mam_rows_from_fixture("l2mam_2011_full", 3)})
        MacSource().walk(1, credentials=CREDS, mac_source="snmp_l2mam", walk_fn=walker)
        self.assertNotIn(BRIDGE_BASE_PORT_IFINDEX, walker.calls)
        self.assertEqual(walker.calls, [L2MAM_2011])

    def test_bridge_tier_reads_the_mapping_column_and_uses_it(self):
        rows = [(full(BRIDGE_FDB_PORT, tail, "10"), "10")
                for tail, _mac in REAL_BRIDGE_TAILS[:2]]
        walker = fake_walk({
            BRIDGE_FDB_PORT: rows,
            BRIDGE_BASE_PORT_IFINDEX: [
                (full(BRIDGE_BASE_PORT_IFINDEX, "10", "52"), "52"),
                (full(BRIDGE_BASE_PORT_IFINDEX, "11", "53"), "53")],
        })
        result = MacSource().walk(1, credentials=CREDS, mac_source="snmp",
                                  walk_fn=walker)
        self.assertEqual(result.tier, "③ BRIDGE 兜底")
        self.assertEqual([r["port_ifindex"] for r in result.rows], [52, 52])
        self.assertIn(BRIDGE_BASE_PORT_IFINDEX, walker.calls)

    def test_a_bridge_port_missing_from_the_mapping_is_a_failure_not_a_skip(self):
        """映射列查不到**不能当 0 行跳过**。

        跳过的后果：那一部分 MAC 从表里静默消失，§4.5 会把它们当成终端离线，
        然后按 `miss_rounds` 推进——**凭空造出一批「离线」**。
        """
        walker = fake_walk({
            BRIDGE_FDB_PORT: [
                (full(BRIDGE_FDB_PORT, REAL_BRIDGE_TAILS[0][0], "10"), "10"),
                (full(BRIDGE_FDB_PORT, REAL_BRIDGE_TAILS[1][0], "99"), "99"),
            ],
            BRIDGE_BASE_PORT_IFINDEX: [
                (full(BRIDGE_BASE_PORT_IFINDEX, "10", "52"), "52")],
        })
        with self.assertRaises(CollectionFailed) as ctx:
            MacSource().walk(1, credentials=CREDS, mac_source="snmp", walk_fn=walker)
        self.assertEqual(ctx.exception.reason, "bridge_port_unmapped")

    def test_exhausted_ladder_fails_instead_of_returning_an_empty_table(self):
        """三级都没有行 → **失败**，不是「成功空表」。

        空表语义会把在线终端打成离线（§4.3 / §4.5）。这是本模块最要紧的一条。
        """
        with self.assertRaises(CollectionFailed) as ctx:
            MacSource().walk(1, credentials=CREDS, mac_source="snmp_l2mam",
                             walk_fn=fake_walk({}))
        self.assertEqual(ctx.exception.reason, "tier_exhausted")

    def test_cli_and_unknown_sources_are_not_failures_but_not_ready(self):
        """`mac_source` 不是 SNMP 两条 → `CollectionNotReady`，**不是**采集失败。

        两者含义完全不同：前者是「这台还没定路」，后者是「这台采失败了」。
        混起来会让 worker 把「没探测」记成「采集失败」。
        """
        for source in ("cli", "unknown"):
            with self.assertRaises(CollectionNotReady):
                MacSource().walk(1, credentials=CREDS, mac_source=source,
                                 walk_fn=fake_walk({}))


class PartialWalkTests(unittest.TestCase):
    """残表三种成因（`partial_walk.json`）——每一种都必须当失败。"""

    def test_every_partial_case_fails_and_names_its_stop_reason(self):
        fixture = load("partial_walk")
        self.assertTrue(fixture["cases"], "夹具空了")
        for case in fixture["cases"]:
            with self.subTest(stop_reason=case["stop_reason"]):
                walker = fake_walk({
                    L2MAM_2011: (case["rows"],
                                 {"completed": case["completed"],
                                  "stop_reason": case["stop_reason"],
                                  "error": case.get("error")})
                })
                with self.assertRaises(CollectionFailed) as ctx:
                    MacSource().walk(1, credentials=CREDS, mac_source="snmp_l2mam",
                                     walk_fn=walker)
                self.assertEqual(ctx.exception.reason, "partial_walk")
                self.assertIn(case["stop_reason"], str(ctx.exception))

    def test_partial_does_not_fall_through_to_the_next_tier(self):
        """残表**不退到下一级**：那是「这一级没读完」，不是「这一级没有」。

        退下去的后果：读到一张残表 + 又读到一级别的表，两张拼起来看着像完整的，
        **真问题被掩盖了**。
        """
        rows = l2mam_rows_from_fixture("l2mam_2011_full", 5)
        walker = fake_walk({
            L2MAM_2011: (rows, {"completed": False, "stop_reason": "error",
                                "error": "No SNMP response received before timeout"}),
            BRIDGE_FDB_PORT: [(full(BRIDGE_FDB_PORT, REAL_BRIDGE_TAILS[0][0], "10"),
                               "10")],
            BRIDGE_BASE_PORT_IFINDEX: [
                (full(BRIDGE_BASE_PORT_IFINDEX, "10", "52"), "52")],
        })
        with self.assertRaises(CollectionFailed):
            MacSource().walk(1, credentials=CREDS, mac_source="snmp_l2mam",
                             walk_fn=walker)
        self.assertEqual(walker.calls, [L2MAM_2011], "残表之后又去读了别的列")

    def test_a_partial_mapping_column_also_fails_the_round(self):
        """映射列自己也是残表时同样失败——**不能只查 FDB 列**。"""
        walker = fake_walk({
            BRIDGE_FDB_PORT: [(full(BRIDGE_FDB_PORT, REAL_BRIDGE_TAILS[0][0], "10"),
                               "10")],
            BRIDGE_BASE_PORT_IFINDEX: ([
                (full(BRIDGE_BASE_PORT_IFINDEX, "10", "52"), "52")],
                                       {"completed": False, "stop_reason": "timeout",
                                        "error": "单包超过 30.0s 未返回"}),
        })
        with self.assertRaises(CollectionFailed) as ctx:
            MacSource().walk(1, credentials=CREDS, mac_source="snmp", walk_fn=walker)
        self.assertEqual(ctx.exception.reason, "partial_walk")


class IllegalMacTests(unittest.TestCase):
    """E1：非法 / 不可解码的索引**跳过**，且**其余行照常进账**。"""

    def test_every_illegal_index_is_skipped_and_the_rest_survives(self):
        good = l2mam_rows_from_fixture("l2mam_2011_full", 3)
        bad = [(f"{L2MAM_2011}.{entry['index']}", "12")
               for entry in load("illegal_mac")["entries"]]
        self.assertEqual(len(bad), 8, "夹具里的坏样本条数变了，先查夹具")
        walker = fake_walk({L2MAM_2011: bad + good})
        result = MacSource().walk(1, credentials=CREDS, mac_source="snmp_l2mam",
                                  walk_fn=walker)
        self.assertEqual(result.skipped_rows, 8)
        self.assertEqual(len(result.rows), len(good), "坏索引把好行也带走了")

    def test_a_single_bad_row_never_fails_the_whole_round(self):
        """这是 E1 的全部意义：**一条坏索引不许把整台记成采集失败**。

        记成失败的话，指向这台交换机的所有台账行都会推进 `miss_rounds`。
        """
        bad = [(f"{L2MAM_2011}.0.1.2.3", "12")]
        walker = fake_walk({L2MAM_2011: bad + l2mam_rows_from_fixture(
            "l2mam_2011_full", 2)})
        result = MacSource().walk(1, credentials=CREDS, mac_source="snmp_l2mam",
                                  walk_fn=walker)
        self.assertEqual(result.skipped_rows, 1)
        self.assertEqual(len(result.rows), 2)


class BridgeIndexTests(unittest.TestCase):
    """索引布局：**实测是纯 6 段**，与 RFC 1493 说的 7 段不同。"""

    def test_six_segments_decode(self):
        self.assertEqual(decode_bridge_index("0.13.129.13.25.180"), "00:0d:81:0d:19:b4")

    def test_other_lengths_are_rejected(self):
        """**按 6 段写死**，不是按 RFC 的 7 段。

        写成 7 段的后果是**每一条都解不出来且不报错**——表看着「读到了」，
        内容全空。判据来自真机三台逐值对拍（406/820/405，342/266/332 行，零例外）。
        """
        for tail in ("0.13.129.13.25.180.7", "0.13.129.13.25", "0.13.129.13.25.180.7.9"):
            self.assertIsNone(decode_bridge_index(tail), tail)

    def test_out_of_range_octets_are_rejected(self):
        self.assertIsNone(decode_bridge_index("0.13.129.13.25.300"))

    def test_the_real_samples_decode_to_the_mac_the_private_table_agrees_on(self):
        """**对着真机实测值**，不对着夹具。

        为什么不用 `port_map_columns.json`：那份装的是**映射列**（`dot1dBasePort` /
        `dot1dBasePortIfIndex`），**不含 FDB 端口列**——索引侧的真机证据在
        `test/2026-10-15-56813-sampling/raw/`，那里的 `fdb_port_std` 索引
        与私有表解出的 MAC 三台全对得上（342/342、266/266、332/332）。
        这里把那四个已核过的尾段钉住，**免得有人把 6 段改回 RFC 的 7 段**。
        """
        for tail, mac in REAL_BRIDGE_TAILS:
            self.assertEqual(decode_bridge_index(tail), mac, tail)

    def test_the_mapping_fixture_covers_the_columns_this_path_needs(self):
        """`port_map_columns.json` 必须含 `dot1dBasePortIfIndex`——**标准表路径要靠它换算**。

        这条是**取数依赖**的守卫：缺了这一列，`snmp` 路径必然全表映射失败。
        """
        bases = {s["oid_base"] for s in load("port_map_columns")["samples"]}
        self.assertIn(BRIDGE_BASE_PORT_IFINDEX, bases)
        self.assertIn("1.3.6.1.2.1.17.1.4.1.1", bases)      # dot1dBasePort


class QbridgeIndexTests(unittest.TestCase):
    """第①级：**布局未经实测**，所以解不出必须报错，不能静默跳过。"""

    def test_hitting_qbridge_with_an_undecodable_index_fails_loudly(self):
        walker = fake_walk({QBRIDGE_FDB_PORT: [
            (full(QBRIDGE_FDB_PORT, REAL_BRIDGE_TAILS[0][0], "52"), "52")]})
        with self.assertRaises(CollectionFailed) as ctx:
            MacSource().walk(1, credentials=CREDS, mac_source="snmp",
                             walk_fn=walker)
        self.assertEqual(ctx.exception.reason, "qbridge_index_unknown")

    def test_qbridge_being_empty_is_not_a_failure(self):
        """这一列**恒 0 行**是已知事实（A1：「表在但空」），所以不算失败，
        由阶梯退到下一级。**0 行与解不出是两回事。**"""
        walker = fake_walk({
            QBRIDGE_FDB_PORT: [],
            BRIDGE_FDB_PORT: [(full(BRIDGE_FDB_PORT, REAL_BRIDGE_TAILS[0][0], "10"),
                               "10")],
            BRIDGE_BASE_PORT_IFINDEX: [
                (full(BRIDGE_BASE_PORT_IFINDEX, "10", "52"), "52")],
        })
        result = MacSource().walk(1, credentials=CREDS, mac_source="snmp",
                                  walk_fn=walker)
        self.assertEqual(result.tier, "③ BRIDGE 兜底")


class CliFallbackGuardTests(unittest.TestCase):
    """没给固件版本时 CLI 仍拒绝。卡住 V600 的是模板，不是「样本还没拿到」。"""

    def test_it_still_refuses(self):
        with self.assertRaises(CollectionNotReady):
            cli_fallback("display mac-address")

    def test_the_message_names_the_real_blocker(self):
        """原措辞「V200/V600 夹具未通过」两处都不准：V200 模板**已过门槛**，
        V600 的**原始样本也拿到了**，卡住的是锁定版模板解析不了它。"""
        try:
            cli_fallback("x")
        except CollectionNotReady as exc:
            message = str(exc)
        self.assertIn("V600R023C00SPC500", message)
        self.assertIn("样本未通过", message)
        self.assertNotIn("V200/V600 夹具未通过", message)


if __name__ == "__main__":
    unittest.main()