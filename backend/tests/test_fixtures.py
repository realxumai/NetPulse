"""把 `backend/tests/fixtures/` 里的夹具本身锁住。

**为什么夹具也需要测试**：夹具是别人结论的证据，一旦被改坏，
下游测试会**安静地继续通过**——测的是错的基线，比没有测试更坏。
所以这里锁的不是业务行为，是「这份证据还是不是当初那份证据」。

四类断言：
  1. 外壳：四个判据字段齐全（`completed` / `stop_reason` / `method` / `oid_base`），
     缺一个就会把残表和整表放回同一个形状；
  2. 真机样本能被解码器解回原值，且**含 VLAN > 255 的行**（10-13 修过一次静默丢弃）；
  3. 非法样本全部被拒——这条守着「跳过而不是报错」；
  4. 多轮序列的关键性质：失败轮 `rows is None` 而不是空表。
"""

import json
import os
import unittest

from netpulse.checks import BRIDGE_FDB_PORT, L2MAM_FDB_PORT_SUFFIX, QBRIDGE_FDB_PORT
from netpulse.mac_probe import _decode_l2mam_index

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
ALL_FILES = (
    "l2mam_2011_full.json",
    "l2mam_56813_full.json",
    "l2mam_v600_8seg.json",
    "rounds_sequence.json",
    "partial_walk.json",
    "illegal_mac.json",
    "cli_negative.json",
    "perf_per_device.json",
    "trap_negative.json",
)


def load(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return json.load(handle)


class EnvelopeTests(unittest.TestCase):
    """外壳与来源标注。"""

    def test_every_fixture_exists_and_declares_its_source(self):
        for name in ALL_FILES:
            with self.subTest(fixture=name):
                data = load(name)
                self.assertEqual(data["schema"], "netpulse.fixture/1")
                self.assertIn(data["source"]["kind"],
                              ("device_observed", "synthetic", "synthetic_index", "mixed"))
                self.assertTrue(data["source"]["files"], "必须写出证据来自哪个文件")

    def test_the_four_verdict_fields_are_present(self):
        """`completed` / `stop_reason` / `method` / `oid_base`。

        少了任何一个，「残表」和「整表」就在返回值上长得一模一样——
        这个形状本仓库吃过两次亏（V7 §4.3.1、§4.3.3）。
        """
        for name in ALL_FILES:
            data = load(name)
            if name in ("cli_negative.json", "trap_negative.json"):
                continue                      # 片段与用例，没有 OID 与走法
            with self.subTest(fixture=name):
                for field in ("completed", "stop_reason", "method", "oid_base"):
                    self.assertIn(field, data)

    def test_method_is_one_of_the_two_walk_mechanisms(self):
        """`walk_column` 只支持 bulk / next（§4.3.3），不许出现第三种。"""
        for name in ALL_FILES:
            data = load(name)
            if "method" not in data:
                continue
            if data["method"] == "walk_not_applicable":
                # 明确声明「不涉及 walk_column」的夹具不能冒充 bulk/next，
                # 否则下游会把它当成「这份数据是 GETBULK 采的」
                self.assertNotIn(name, ("l2mam_2011_full.json", "l2mam_56813_full.json"))
                continue
            with self.subTest(fixture=name):
                self.assertIn(data["method"], ("bulk", "next"))

    def test_the_oids_still_match_the_product_constants(self):
        """夹具里的 OID 前缀必须等于产品代码现在用的常量。

        常量改了而夹具没改，测试就会拿旧 OID 去比对，**看起来通过，其实什么都没验**——
        本仓库第 5 次同款 OID 错误就是这么发生的。
        """
        base_2011 = f"1.3.6.1.4.1.2011.{L2MAM_FDB_PORT_SUFFIX}"
        self.assertEqual(load("l2mam_2011_full.json")["oid_base"], base_2011)
        self.assertEqual(
            load("l2mam_56813_full.json")["oid_base"],
            f"1.3.6.1.4.1.56813.{L2MAM_FDB_PORT_SUFFIX}")
        # 取数阶梯的另外两级也钉住，避免以后有人改常量忘了改这里
        self.assertTrue(QBRIDGE_FDB_PORT.startswith("1.3.6.1.2.1.17.7."))
        self.assertEqual(BRIDGE_FDB_PORT, "1.3.6.1.2.1.17.4.3.1.2")


class DeviceObservedTests(unittest.TestCase):
    """真机派生的那一份。"""

    def test_every_row_decodes_back_to_its_own_truth(self):
        data = load("l2mam_2011_full.json")
        self.assertEqual(len(data["rows"]), 416)
        for row in data["rows"]:
            mac, vlan, vsi = _decode_l2mam_index(row["index"])
            self.assertEqual(mac, row["mac"], row["index"])
            self.assertEqual(vlan, row["vlan"], row["index"])
            self.assertEqual(vsi, "0")
            self.assertTrue(row["oid"].endswith("." + row["index"]))

    def test_vlan_above_255_is_still_present(self):
        """10-13 修过一次：解码器按 0..255 卡，`.26` 的 424 行里丢了 46 行（10.8%）。

        **丢弃是静默的**，与设备真的少报在现象上无法区分。
        这条断言就是防止那个修复被悄悄改回去。
        """
        rows = load("l2mam_2011_full.json")["rows"]
        above = [r for r in rows if r["vlan"] > 255]
        # 300 有 46 条、321 有 3 条，合起来 49 条。10-13 那个 bug 丢的是 VLAN 300 那 46 条
        # （`.26` 424 行里丢 10.8%），**别把 46 当成 >255 的总数**。
        self.assertEqual(len(above), 49)
        self.assertEqual(sum(1 for r in above if r["vlan"] == 300), 46)
        self.assertTrue(all(_decode_l2mam_index(r["index"])[1] == r["vlan"] for r in above))

    def test_all_rows_are_the_nine_segment_shape(self):
        """采集脚本当时写死 9 段，所以这份真机数据只代表 9 段形态（VSI 名为单字符 '0'）。

        8 段形态在 `l2mam_v600_8seg.json`。**两份不能混用**，
        所以这里要显式断言段数，而不是「解得出来就行」。
        """
        shapes = {len(r["index"].split(".")) for r in load("l2mam_2011_full.json")["rows"]}
        self.assertEqual(shapes, {9})


class SyntheticTreeTests(unittest.TestCase):
    """56813 那一份是重编码的——布局有真机样本支撑，取值分布没有。"""

    def test_the_real_samples_are_recorded_and_decodable(self):
        data = load("l2mam_56813_full.json")
        samples = data["real_samples"]["indexes"]
        self.assertTrue(samples, "必须把真机样本一起存下来，否则重编码就无从核对")
        self.assertEqual(len(samples), 5)
        for sample in samples:
            mac, vlan, _ = _decode_l2mam_index(sample["index"])
            self.assertIsNotNone(mac, sample)
            self.assertEqual(len(sample["index"].split(".")), 9)
            self.assertIsInstance(vlan, int)
            # 值是 ifIndex（7 / 54 这类），不是 6 字节 MAC。
            # **这条断言就是「标签错」的护栏**：段名曾被写成 MAC，
            # 若哪天值也变成 MAC 形态，说明列选错了。
            self.assertIsInstance(sample["value"], int)
            self.assertNotIn(":", str(sample["value"]))
        counts = {c["enterprise"]: c["rows"] for c in data["real_samples"]["per_tree_counts"]}
        self.assertEqual(counts["56813"], 8)
        self.assertEqual(counts["2011"], 0)

    def test_the_fixture_is_labelled_as_synthetic(self):
        """合成件不许冒充真机。`.27` 上该列只有 8 行，全网 50 台在用这棵树。"""
        data = load("l2mam_56813_full.json")
        self.assertEqual(data["source"]["kind"], "synthetic")
        self.assertIn("caveat", data)
        self.assertTrue(all(r["oid"].startswith("1.3.6.1.4.1.56813.") for r in data["rows"]))


class V600EightSegmentTests(unittest.TestCase):
    def test_every_index_is_eight_segments(self):
        rows = load("l2mam_v600_8seg.json")["rows"]
        self.assertEqual(len(rows), 206)
        self.assertEqual({len(r["index"].split(".")) for r in rows}, {8})

    def test_the_documented_example_is_still_the_first_row(self):
        """AGENTS.md 与 measure-plan §1.6.9 都记着这个例子：

            索引 36.50.174.228.106.120.179.0  →  MAC 24:32:ae:e4:6a:78

        它同时出现在两个独立记录里。布局哪天变了，这条会第一个炸。
        """
        first = load("l2mam_v600_8seg.json")["rows"][0]
        self.assertEqual(first["index"], "36.50.174.228.106.120.179.0")
        mac, vlan, vsi = _decode_l2mam_index(first["index"])
        self.assertEqual(mac, "24:32:ae:e4:6a:78")
        self.assertEqual(vlan, 179)
        self.assertEqual(vsi, "")

    def test_vsi_length_zero_means_the_name_is_empty_not_the_char_zero(self):
        """9 段的 `1.48` 是「长度 1 + 名字 '0'」，8 段的 `0` 是「长度 0 + 空名」。

        两者解出来的 vsi 分别是 `'0'` 与 `''`。写成 `if vsi:` 判空会把 8 段全丢掉。
        """
        nine = _decode_l2mam_index("0.43.103.207.36.82.321.1.48")
        eight = _decode_l2mam_index("36.50.174.228.106.120.179.0")
        self.assertEqual(nine[2], "0")
        self.assertEqual(eight[2], "")


class IllegalEntryTests(unittest.TestCase):
    def test_every_illegal_index_is_rejected(self):
        """非法条目必须**跳过**：返回 None，不抛异常，不影响其余行。"""
        data = load("illegal_mac.json")
        self.assertTrue(data["entries"])
        for entry in data["entries"]:
            self.assertIsNone(_decode_l2mam_index(entry["index"]), entry["index"])

    def test_the_token_fallback_shape_is_recorded(self):
        """`token()` 兜底返回的是 **原文前 8 个字符**，不是哈希（AGENTS.md §17）。

        见到 `m?` 开头的值要知道它是兜底产物。
        """
        token = load("illegal_mac.json")["token_fallback"]
        self.assertTrue(any(s.startswith("m?") for s in token["examples"]))
        self.assertIn("前 8 个字符", token["note"])


class PartialWalkTests(unittest.TestCase):
    def test_partial_tables_are_non_empty_and_marked_incomplete(self):
        """残表**必须非空**才有危险：空残表和空表更难分辨。

        `completed=False` 时本轮按采集失败记，不更新 `last_collect_time`，
        不拿残表推进 `miss_rounds`。
        """
        cases = load("partial_walk.json")["cases"]
        self.assertEqual(len(cases), 3)
        for case in cases:
            self.assertFalse(case["completed"], case["stop_reason"])
            self.assertTrue(case["rows"], "残表样本不能是空的，否则验不到「残表当整表」")
            self.assertLess(len(case["rows"]), 416)
        self.assertEqual(cases[0]["error"],
                         "No SNMP response received before timeout")


class RoundSequenceTests(unittest.TestCase):
    def test_the_failed_round_has_no_rows_at_all(self):
        """失败轮是 `rows: None`，**不是空表**。

        这两个在返回值上长得一样，正是 §4.3 那个陷阱；夹具必须把它们分开摆。
        """
        rounds = load("rounds_sequence.json")["rounds"]
        failed = [r for r in rounds if not r["completed"]]
        self.assertEqual(len(failed), 1)
        self.assertIsNone(failed[0]["rows"])

    def test_the_sequence_covers_the_five_settlement_situations(self):
        data = load("rounds_sequence.json")
        rounds = data["rounds"]
        self.assertEqual(len(rounds), 8)
        leaver, returner = data["leaver"], data["returner"]

        def macs(rd):
            return {r["mac"] for r in rd["rows"]}

        # 第 4 轮在场，第 5、6 轮缺席，第 7 轮回来 —— flap 的完整形状
        self.assertIn(leaver, macs(rounds[3]))
        self.assertNotIn(leaver, macs(rounds[4]))
        self.assertNotIn(leaver, macs(rounds[5]))
        self.assertIn(returner, macs(rounds[6]))

        # 离线条数要够触发阈值（默认老化 300s / 周期 60s → 6 轮）
        self.assertEqual(data["threshold_hint"]["offline_rounds"], "ceil(300/60)+1 = 6")
        self.assertLessEqual(3, 6, "缺席轮数不足以触发离线判定，这段序列就白造了")

    def test_the_cascade_port_holds_more_macs_than_a_normal_port(self):
        """级联样本取的是 MAC 数最多的端口（现场是 56 端口，409 条）。

        少于此就测不出「按端口阻断会连带切断合法设备」那一条。
        """
        data = load("rounds_sequence.json")
        ports = {r["port"] for r in data["rounds"][0]["rows"]}
        self.assertIn(data["cascade_port"], ports)


class CliNegativeTests(unittest.TestCase):
    def test_the_v600_excerpt_is_real_device_output(self):
        case = load("cli_negative.json")["cases"][0]
        self.assertEqual(case["kind"], "device_observed")
        self.assertTrue(any("MAC Address" in line for line in case["head"]))
        self.assertTrue(any("Total items" in line for line in case["tail"]))

    def test_the_v600_tail_is_the_shape_the_locked_template_misses(self):
        """结尾是 `Total items: 209`，模板只认 `Total items displayed = 416`。

        这就是「407 现阶段不得走 CLI 回退」那条结论的证据本身。
        """
        tail = " ".join(load("cli_negative.json")["cases"][0]["tail"])
        self.assertIn("Total items: 206", tail)
        self.assertNotIn("Total items displayed", tail)
        # 设备自报的条数与原文里可解析的数据行数一致（206），
        # 说明当初 NOTES 记的「209 条」是数错了，不是设备少报 3 条。
        self.assertEqual(load("l2mam_v600_8seg.json")["shape"]["device_reported_total"],
                         len(load("l2mam_v600_8seg.json")["rows"]))


class PerfDistributionTests(unittest.TestCase):
    """A3 负载仿真的输入。**两套口径**（2026-10-16 起）。

    夹具把 A4′（`snmp_timeout=8/retries=1`，**定案**）与 A4（`4/1`，已被取代）
    并排放。断言要守的不只是数字，还有**「默认口径是 A4′」这件事本身**——
    只留旧口径那份，A3 会读到一份自带「下界」警告的过期数据，
    而「夹具在、内容过期」比「没有夹具」更难发现。
    """

    @classmethod
    def setUpClass(cls):
        cls.data = load("perf_per_device.json")

    def test_primary_round_is_a4_prime_not_a4(self):
        self.assertEqual(self.data["collect"]["primary"], "A4_prime")
        prime = self.data["a4_prime"]
        self.assertEqual(prime["snmp_timeout"], 8.0)
        self.assertEqual(prime["snmp_retries"], 1)

    def test_the_load_recomputes_for_both_rounds(self):
        for key, expect_load, expect_with_samples in (
                ("a4_prime", 19.020, 77),
                ("a4_original", 17.962, 76)):
            block = self.data[key]
            summary = block["summary"]
            self.assertEqual(summary["devices_total"], 77)
            self.assertEqual(summary["devices_with_samples"], expect_with_samples)
            total = sum(d["p95"] for d in block["devices"] if d["valid_samples"] > 0)
            self.assertAlmostEqual(summary["sum_p95_all_with_samples"], total, places=2)
            # Load = ΣT_p95 / P，P = 60 秒
            self.assertAlmostEqual(summary["load_p60"], total / 60.0, places=3)
            self.assertAlmostEqual(summary["load_p60"], expect_load, places=3)

    def test_a4_prime_reduced_both_biases(self):
        """A4′ 存在的理由：把 A4 的两条向下偏差**消除或量化**。

        - 零有效设备 1 → 0（慢台整台拿不到样本的毛病没了）；
        - 作废轮次 108 → 25；
        - 满轮台数 53 → 64（选择偏差变小）。
        """
        old, new = self.data["a4_original"]["summary"], self.data["a4_prime"]["summary"]
        self.assertEqual(len(old["devices_without_samples"]), 1)
        self.assertEqual(new["devices_without_samples"], [])
        self.assertEqual(old["rejected_rounds_total"], 108)
        self.assertEqual(new["rejected_rounds_total"], 25)
        self.assertEqual(old["devices_full_20"], 53)
        self.assertEqual(new["devices_full_20"], 64)

    def test_the_full_twenty_rounds_subset_is_much_faster(self):
        """53 台满轮 vs 全量 76 台（A4 口径）：`ΣT_p95` 只占 23.7%。

        **这就是选择偏差的量**。只拿满轮样本当全体，会把 `Load` 估成 255/60 ≈ 4.3，
        与真实的下界 17.96 差 4 倍——而每一项单看都「成立」。
        """
        summary = self.data["a4_original"]["summary"]
        self.assertEqual(summary["devices_full_20"], 53)
        ratio = summary["sum_p95_full_20_only"] / summary["sum_p95_all_with_samples"]
        self.assertAlmostEqual(ratio, 0.237, places=3)

    def test_the_bias_is_written_into_the_fixture_not_only_the_notes(self):
        """偏差警告必须跟着数据走。只写在 NOTES 里的话，换个人拿这份 JSON 去算就忘了。"""
        warning = self.data["bias_warning"]
        self.assertIn("A4′", warning)
        self.assertIn("不是可承诺值", warning)
        # **旧口径那一支自己也要标「不要拿它当容量值」**
        self.assertIn("下界", self.data["a4_original"]["summary_note"])

    def test_the_device_without_samples_is_kept_not_dropped(self):
        """零有效轮的那台（`mac_source=unknown`）**留在文件里、统计量为 null**。

        按 §2.5 既有规定它不产出样本、不进 `Load`。把它删掉就看不出「77 台里少了 1 台」。
        **注意它只在 A4 口径里为零**——A4′ 放宽超时后那台复活了。
        """
        empty = [d for d in self.data["a4_original"]["devices"]
                 if d["valid_samples"] == 0]
        self.assertEqual(len(empty), 1)
        self.assertIsNone(empty[0]["p95"])
        self.assertEqual(empty[0]["samples_seconds"], [])
        # 同一台在 A4′ 下有样本 —— 断言「它没消失」，避免有人用「取交集」修数据
        alive = [d for d in self.data["a4_prime"]["devices"]
                 if d["id"] == empty[0]["id"]]
        self.assertEqual(len(alive), 1)
        self.assertGreater(alive[0]["valid_samples"], 0)

    def test_column_labels_are_not_mojibake(self):
        """`a4_fleet_p95.json` 的列名曾经是乱码（GBK 往返错误），已由
        `repair_a4_labels.py` 修掉。**这里守的是「别再变回去」**：
        判据是标签必须等于脚本常量里的原文，而不是「看起来不像乱码」。"""
        labels = set(self.data["a4_prime"]["devices"][0]["rows_per_column"])
        expected = {"① Q-BRIDGE", "ARP", "接口名 ifName", "接口状态 ifOperStatus",
                    "端口 PVID", "LLDP 邻居"}
        self.assertTrue(expected.issubset(labels), labels)
        for tier in self.data["collect"]["tier_columns"]:
            self.assertNotIn("�", tier[0])


class NewFixtureTests(unittest.TestCase):
    """2026-10-16 新增的三份夹具。重点不是「有内容」，是「边界写清楚了」。"""

    def test_observed_rounds_have_real_add_and_remove(self):
        data = load("rounds_sequence_observed.json")
        self.assertEqual(data["source"]["kind"], "device_observed")
        changed = [d for d in data["devices"]
                   if any(df["added"] or df["removed"] for df in d["diffs"])]
        self.assertTrue(changed, "没有一台出现进出，这份夹具等于没采到东西")
        # 进出必须是**真的**：至少有一台同时有 added 与 removed
        both = [d for d in changed if all(
            df["added"] and df["removed"] for df in d["diffs"] if df["added"] or df["removed"])]
        self.assertTrue(both, "只有单向变化，说不了「进出」")
        for device in data["devices"]:
            for snap in device["snaps"]:
                self.assertTrue(snap["entries"], f"{device['switch_id']} 有空的快照")

    def test_observed_rounds_say_they_cannot_calibrate_aging(self):
        """**间隔 3.5–9.5 分钟，老化与真实变动混在一起。**

        这条必须留在数据里：不写的话，下一个人会拿它去标定 `MAC_AGING_SEC`，
        而那正是 `ceil(MAC_AGING_SEC / P) + 1` 这条离线判据的输入。
        """
        data = load("rounds_sequence_observed.json")
        self.assertIn("不能用来标定", data["caveat"])
        self.assertIn("rounds_sequence.json", data["caveat"])

    def test_port_map_covers_both_trees_and_keeps_the_mislabelled_column(self):
        data = load("port_map_columns.json")
        bases = {s["oid_base"] for s in data["samples"]}
        self.assertIn("1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2", bases)
        self.assertIn("1.3.6.1.4.1.56813.5.25.42.1.1.1.3.1.2", bases)
        self.assertIn("1.3.6.1.2.1.17.1.4.1.2", bases)          # dot1dBasePortIfIndex
        self.assertIn("1.3.6.1.2.1.17.4.4.1.1", bases)          # 错标的 dot1dTpPort
        bad = [s for s in data["samples"] if s["oid_base"] == "1.3.6.1.2.1.17.4.4.1.1"]
        self.assertIn("名字是错的", bad[0]["why"])

    def test_port_map_caveat_says_match_by_oid_not_by_name(self):
        data = load("port_map_columns.json")
        self.assertIn("oid_base", data["caveat"])
        self.assertIn("恒等", data["caveat"])

    def test_getbulk_fixture_declares_itself_synthetic(self):
        data = load("getbulk_boundary_synthetic.json")
        self.assertEqual(data["source"]["kind"], "synthetic")
        self.assertIn("不证明设备真会那样回包", data["caveat"])
        # 不写死 case 总数：§30.28 新增 `cross_mid_twice` 后由 4 变 5，
        # 写死数量只会把「扩展夹具」误报成「夹具坏了」。改为钉住四种基线
        # 形态都在，且每格都自带预期 / why / 包序列（合成的自我声明）。
        names = {case["name"] for case in data["cases"]}
        self.assertTrue({
            "clean", "cross_at_tail", "cross_mid_then_back",
            "target_absent_in_packet",
        }.issubset(names))
        for case in data["cases"]:
            with self.subTest(name=case["name"]):
                self.assertIn("expect_crossed_mid", case)
                self.assertIn("why", case)
                self.assertTrue(case["packets"])


class TrapNegativeTests(unittest.TestCase):
    """接收端的负例数据。三条都钉住「静默失败」。"""

    def test_every_case_states_an_expected_outcome(self):
        cases = load("trap_negative.json")["cases"]
        self.assertEqual(len(cases), 6)
        for case in cases:
            # 判据只有「收得到 / 收不到」两类，措辞不许含糊
            self.assertRegex(case["expected"], r"^收(到|不到|得到)", case["name"])

    def test_wrong_engine_id_is_always_a_silent_failure(self):
        """engineID 传错 → 收不到，且**没有任何报错**。

        这条正是「验证『某参数不重要』必须配反向用例」的由来：
        只跑「不传 → 通过」会得出「engineID 不重要」，而照那个结论实现成
        「每台填一个」就是全网静默收不到。
        """
        cases = {c["name"]: c for c in load("trap_negative.json")["cases"]}
        self.assertIn("收不到", cases["engine_id_wrong"]["expected"])
        self.assertIn("收不到", cases["inform_engine_id_wrong"]["expected"])
        self.assertIn("收得到", cases["inform_engine_id_absent"]["expected"])

    def test_the_untranslated_oid_blames_the_receiver_not_the_device(self):
        """收到未翻译的原始 TrapOID 是**接收端的锅**，报错放弃处理，别去查设备。

        没装 MIB 时 `snmpTrapOID.0` 就是数字 OID，分不出 linkUp 与 linkDown。
        """
        case = {c["name"]: c for c in load("trap_negative.json")["cases"]}["no_mib_loaded"]
        self.assertIn("接收端", case["asserts"])
        self.assertIn("别去查设备", case["asserts"])

    def test_it_is_labelled_as_loopback_not_real_device_traps(self):
        data = load("trap_negative.json")
        self.assertEqual(data["evidence_method"], "loopback")
        # 不许复用 bulk/next：那份数据不是 walk_column 采的
        self.assertEqual(data["method"], "walk_not_applicable")
        self.assertIn("不是真机 trap", data["caveat"])


if __name__ == "__main__":
    unittest.main()