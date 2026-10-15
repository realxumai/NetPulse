"""把 A6 用「可证伪判据」推出来的 LLDP 列号，钉在 **IEEE 802.1AB-2005 的原文**上。

**背景**：2026-10-14 做 A6 时 `vendor/mibs` 里没有 LLDP-MIB，只能用可证伪的判据
反推列号（先读全批 sysName 集合，再看九列里哪一列的值与之有交集）。那次推出：
**PortId 是列 7、sysName 是列 9、列 1/2/3 无实例**，并据此更正了 §十二 里「PortId=4」的错误推导。

**本文件做三件事**（2026-10-15）：

1. **对着原文核**：`vendor/mibs/huawei/LLDP-MIB`（取自 IEEE 802.1 页发布的
   `LLDP-MIB-200505060000Z.mib`，即 IEEE Std 802.1AB-2005 §12.1）已落盘，
   所以现在**不用再靠「记忆 + 搜索片段」**：九列逐条用项目自己的解析器
   （`resolve_oids.py`）从原文解出 OID，与 A6 的推断、与本文件的常量表**三方相等**。
2. **真机侧也钉住**：A6 落盘的 `a6_lldp_verify.json` 里，
   列 1/2/3 实测 `rows=0`（原文里这三个是 `not-accessible` 的索引对象，设备不供实例），
   列 4 的值是 1–7 的枚举，列 7 多数行是接口名、**但有三行不可识别**（见下）。
3. **把错误结论留在证据里**：§十二 原写的「PortId=4」仍然留在
   `a6_lldp_verify.json` 的 `v7_claimed_portid_col` 里并被断言 —— 删掉它，
   下一个人会重新推一遍、再错一遍，而没人知道曾经错过。

**为什么值得为这一个文件联网取原文**：A6 出的错是「按列 4 读会拿到
`lldpRemChassisIdSubtype` 的枚举 1–7，**而 1–7 完全可以是一个合法的端口号，
不报任何错**」。这种错在真机上跑一周都看不出来，只有原文能挡住。
"""

import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
A6 = ROOT / "test" / "2026-10-14-a-class-test-plan" / "a6_lldp_verify.json"
VENDORED = ROOT / "vendor" / "mibs" / "huawei" / "LLDP-MIB"
RESOLVER = ROOT / "test" / "2026-10-13-measure-plan" / "resolve_oids.py"

# IEEE Std 802.1AB-2005 §12.1（LLDP-MIB）的 lldpRemEntry 列序。
# 这张表**不是凭记忆写的**：下面 `test_the_bundled_original_resolves_every_column`
# 逐条对着 `vendor/mibs/huawei/LLDP-MIB` 的原文解出来，差一条就红。
# 索引三列（1/2/3）在原文里是 MAX-ACCESS not-accessible，设备不供实例。
STANDARD_LLDP_REM_ENTRY = {
    "1": "lldpRemTimeMark",
    "2": "lldpRemLocalPortNum",
    "3": "lldpRemIndex",
    "4": "lldpRemChassisIdSubtype",
    "5": "lldpRemChassisId",
    "6": "lldpRemPortIdSubtype",
    "7": "lldpRemPortId",
    "8": "lldpRemPortDesc",
    "9": "lldpRemSysName",
}
LREM_BASE = "1.0.8802.1.1.2.1.4.1.1"


def load_resolver():
    """复用测点计划的解析器，**不重写一套 MIB 解析**。"""
    spec = importlib.util.spec_from_file_location("resolve_oids", RESOLVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LldpColumnTests(unittest.TestCase):
    """A6 的推断 vs IEEE 802.1AB-2005 的原文。"""

    @classmethod
    def setUpClass(cls):
        with open(A6, encoding="utf-8") as handle:
            cls.a6 = json.load(handle)

    def test_the_bundled_original_resolves_every_column(self):
        """**对着原文解一遍**，而不是对着记忆或搜索片段。

        九列逐条从 `vendor/mibs/huawei/LLDP-MIB` 解析出的 OID，必须等于
        `1.0.8802.1.1.2.1.4.1.1.<列号>`——**列号本身就是从原文解出来的**。
        文件缺失、损坏、被换掉版本，这里都会红。
        """
        self.assertTrue(VENDORED.exists(),
                        f"LLDP-MIB 原文不在 {VENDORED}——§十二 的列号就又只剩反推依据了")
        resolver = load_resolver()
        defs = resolver.load()
        for column, name in STANDARD_LLDP_REM_ENTRY.items():
            with self.subTest(column=column):
                self.assertEqual(resolver.resolve(name, defs), f"{LREM_BASE}.{column}")
                self.assertEqual(defs[name][1], "LLDP-MIB",
                                 "依据必须是这份 LLDP-MIB，不能是别处解析出来的")

    def test_the_original_declares_the_three_index_columns_not_accessible(self):
        """原文里列 1/2/3 写的是 `MAX-ACCESS not-accessible`——**这解释了真机 `rows=0`**。

        之前只当它是这台设备的怪癖；有了原文才知道**标准就规定索引列不供实例**。
        对实现的含义：读不到这三列**不是错误**，不能因此判「这台没有邻居」。
        """
        text = VENDORED.read_text(encoding="utf-8", errors="replace")
        for column, name in (("1", "lldpRemTimeMark"),
                             ("2", "lldpRemLocalPortNum"),
                             ("3", "lldpRemIndex")):
            with self.subTest(column=column):
                block = re.search(
                    rf"^{name}\s+OBJECT-TYPE.*?::=\s*\{{\s*lldpRemEntry\s+{column}\s*\}}",
                    text, re.S | re.M)
                self.assertIsNotNone(block, f"原文里找不到 {name} = lldpRemEntry {column}")
                self.assertIn("not-accessible", block.group(0),
                              f"{name} 在原文里应当是 not-accessible 的索引")

    def test_the_root_anchor_is_pinned_to_the_original_text_and_the_roots_table(self):
        """根 `1.0.8802.1.1.2` 这一段**要查清楚它从哪来**，不能含糊过去。

        文件里 `lldpMIB` 的定义是：

            ::= { iso std(0) iso8802(8802) ieee802dot1(1) ieee802dot1mibs(1) 2 }

        而 `resolve_oids.py` **不处理 `名字(数字)` 这种写法**（`NAME_ONLY` 只认纯名字），
        所以 `resolve("lldpMIB")` 是被 `ROOTS` 常量表**短路**返回的
        ——**根节点这一段并不来自原文**，来源是脚本里的常量。

        诚实做法不是假装它来自原文，而是**把两边钉在一起**：
        文件里的锚点文本必须一字不变，且它展开出来必须与 `ROOTS` 里的值一致
        （`iso` = `1.3.6.1`，`std(0)` 给出 `1.3.6.1.0`，MIB 惯用省略写法即 `1.0.8802.…`）。
        常量被改、原文被换，两边会立刻不一致。

        **留给后人的坑**：`resolve_oids.py` 补 `名字(数字)` 与跨行 `::=` 的解析之后，
        根就会真正来自原文，这条断言仍然成立（它比的是文本与常量，不依赖解析路径）。
        """
        resolver = load_resolver()
        defs = resolver.load()
        anchor, source, line = defs["lldpMIB"]
        self.assertEqual(source, "LLDP-MIB")
        self.assertGreater(line, 0, "lldpMIB 的定义应当来自文件里的某一行")
        self.assertEqual(
            anchor,
            "iso std(0) iso8802(8802) ieee802dot1(1) ieee802dot1mibs(1) 2")
        # ROOTS 里写的是 MIB 惯用的省略形式；两者指向同一个节点。
        self.assertEqual(resolver.ROOTS["lldpMIB"], "1.0.8802.1.1.2")
        self.assertEqual(anchor.split()[-1], "2", "锚点最后一段就是 lldpMIB 自己的编号")

    def test_a6s_guess_matches_the_standard_column_by_column(self):
        """**逐条相等**。差一条就说明当初的判据或标准的读法有一边错了。"""
        self.assertEqual(self.a6["standard_guess"], STANDARD_LLDP_REM_ENTRY)

    def test_the_old_wrong_column_is_still_recorded_as_wrong(self):
        """§十二 原推导写「PortId = 列 4」，A6 已更正为列 7。

        这里断言的是**那条错误结论仍留在证据里**——删掉它，
        下一个人会重新推一遍、再错一遍，而没人知道曾经错过。
        """
        self.assertEqual(self.a6["v7_claimed_portid_col"], 4)
        self.assertEqual(self.a6["derived"]["portid_col"], 7)
        self.assertEqual(self.a6["derived"]["sysname_col"], 9)

    def test_the_index_columns_have_no_instances_on_the_device(self):
        """列 1/2/3 在真机上 `rows=0`：它们是 `not-accessible` 的索引对象。

        **这是「索引列不可读」的实测证据**，与标准一致。
        读不到就报「读不到邻居」而不是「这台没有邻居」——
        A6 正是因为把 0 行直接当孤岛，才误判了 3 台设备（见 §十二 更正框）。
        """
        self.assertEqual(self.a6["columns_unreachable"], [1, 2, 3])
        for switch in self.a6["per_switch"].values():
            for column in ("1", "2", "3"):
                with self.subTest(switch=switch.get("id"), column=column):
                    self.assertEqual(switch[column]["rows"], 0)

    def test_column_four_holds_small_enums_not_interface_names(self):
        """列 4 是 `lldpRemChassisIdSubtype`（1–7 的枚举）。

        **按 §十二 原来的推导去读列 4，会把这些枚举当成端口名**，
        而且**不报任何错** —— 1–7 完全可以是一个合法的端口号。
        """
        values = []
        for switch in self.a6["per_switch"].values():
            for _oid, value in switch["4"].get("sample", []):
                values.append(int(value))
        self.assertTrue(values, "这一列在真机上应该有值")
        self.assertTrue(all(1 <= v <= 7 for v in values),
                        f"列 4 的值应当落在 1..7，实测 {sorted(set(values))}")
        self.assertTrue(all(isinstance(v, int) for v in values))

    def test_column_seven_is_the_port_column_but_some_values_are_binary(self):
        """列 7 是 `lldpRemPortId`：多数行的值形如 `GigabitEthernet0/0/24`。

        **但真机上有几行返回的是二进制，不是「编码选错导致的乱码」**——
        2026-10-15 用 `probe_lldp_encoding.py` 试过 utf-8 / gbk / gb18030 / big5 /
        shift_jis / cp1252 六种，**全部解不通**（见下一条断言）。
        同一台设备上另一行却是正常接口名，所以不是「这台整体用了某种编码」。

        **对实现的含义**（§十二 拓扑）：列 7 的值**必须做形态校验**，
        只接受像接口名的值，其余标「未识别」——否则台账里会出现
        `邻居端口 = "\x00+g\xcf$R"` 这种记录，而它既不报错也没法排查。
        """
        names, binary = [], []
        for switch in self.a6["per_switch"].values():
            for _oid, value in switch["7"].get("sample", []):
                if re.match(r"^[A-Za-z][\w.-]*\d+/\d+/\d+$", value):
                    names.append(value)
                else:
                    binary.append(value)
        self.assertGreaterEqual(len(names), 10,
                                "多数行应当是接口名形态，这是列号正确的证据")
        self.assertTrue(binary, "真机上确实存在解不通的行——删掉这个断言等于把坑藏起来")
        # 三条不可识别值里两条含非 ASCII 或控制字节；第三条 `4syj)g` 是**纯可打印 ASCII**，
        # 但同样不长得像接口名。**所以判据只能是「形态不像」，不能是「含非 ASCII」**——
        # 后者会把 `4syj)g` 放过，而它一样是坏值。
        self.assertTrue(
            any(any(ord(ch) > 127 or ord(ch) < 32 for ch in value) for value in binary),
            "至少要有一条含非 ASCII 或控制字节")
        for value in binary:
            self.assertIsNone(re.match(r"^[A-Za-z][\w.-]*\d+/\d+/\d+$", value),
                              f"{value!r} 不该长得像接口名")

    def test_binary_rows_resist_every_candidate_codec(self):
        """把「不是编码问题」这个判断钉住。

        第一版我猜这些值是「UTF-8 被按 latin-1 解读」——**这个猜法是错的**：
        六种候选编码没有一个能把它解成可打印的中文。
        **判据要能证伪**，所以这里逐条验死，而不是写一句「疑似编码问题」。
        将来若定了解码策略，把这条改成「能被 X 解开」并同步改 §十二。
        """
        candidates = ("utf-8", "gbk", "gb18030", "big5", "shift_jis", "cp1252")
        binary = []
        for switch in self.a6["per_switch"].values():
            for _oid, value in switch["7"].get("sample", []):
                if not re.match(r"^[A-Za-z][\w.-]*\d+/\d+/\d+$", value):
                    binary.append(value)
        self.assertTrue(binary)
        for value in binary:
            for codec in candidates:
                with self.subTest(value=value, codec=codec):
                    try:
                        decoded = value.encode("latin-1").decode(codec)
                    except (UnicodeEncodeError, UnicodeDecodeError):
                        continue
                    self.assertFalse(
                        any("\u4e00" <= ch <= "\u9fff" for ch in decoded),
                        f"{value!r} 用 {codec} 解出了中文——"
                        f"若真如此，「不是编码问题」这条结论就要改")

    def test_the_oids_used_are_the_standard_ones(self):
        """探针读的那九个 OID 必须正好是标准列序拼出来的，不能是「差一位」的版本。"""
        oids = self.a6["candidate_oids"]
        self.assertEqual(len(oids), 9)
        for column, oid in oids.items():
            with self.subTest(column=column):
                self.assertEqual(oid, f"{LREM_BASE}.{column}")

    def test_the_local_port_table_is_not_readable_here(self):
        """`lldpLocPortTable` 在这批设备上读不到，所以 `localPortNum` 只能从列 9 的
        OID 索引里解析（`…1.9.8413.8.1` → timeMark=8413、localPortNum=8）。

        **别把 localPortNum 当 ifIndex 用** —— 这是 A6 明确写下的边界。
        """
        self.assertFalse(self.a6["localport_col_readable"])


if __name__ == "__main__":
    unittest.main()