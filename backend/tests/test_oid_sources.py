"""守住 `vendor/mibs` 的原文闭包：**产品用到的每个 OID，要么能在原文里逐字找到，
要么在例外表里写清「为什么找不到」**。

**为什么要做成测试而不是一次性脚本**：本仓库已经因为「拿没核过的标识符去测、去写」
栽过五次（`hwL2IfPortIfIndex` / `dot1dTpPort` / `dot1dBasePortTable` / ARP 的 MAC 列 /
以及 LLDP 的列号）。一次性脚本只能查一次当时的情况；**写进测试之后，
下一个加 OID 的人绕不过去**——他要么补原文，要么写下理由。

被测脚本：`test/2026-10-15-oid-closure/check_oid_sources.py`（纯本地文本处理）。
它复用 `test/2026-10-13-measure-plan/resolve_oids.py` 的解析器，
**不复写**——那套排版适配是踩着坑调出来的，抄第二份迟早与第一份走散。
"""

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECKER = ROOT / "test" / "2026-10-15-oid-closure" / "check_oid_sources.py"


def load_checker():
    spec = importlib.util.spec_from_file_location("check_oid_sources", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OidSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.checker = load_checker()
        resolver = cls.checker.load_resolver()
        cls.defs = resolver.load()
        cls.index = cls.checker.reverse_index(cls.defs)

    def documented(self) -> set[str]:
        declared = {oid for oid, _why in self.checker.USED_BY_CODE}
        collected = {oid for oid, _where in self.checker.collect_from_code()}
        return declared | collected

    def test_no_oid_is_unaccounted_for(self):
        """清单里每个 OID 都必须「原文可核 / 常量依据 / 已登记例外」三者之一。"""
        unaccounted = []
        for oid in self.documented():
            if self.index.get(oid):
                continue
            bare = self.checker.strip_instance(oid)
            if bare and self.index.get(bare):
                continue
            if oid not in self.checker.KNOWN_UNDOCUMENTED:
                unaccounted.append(oid)
        self.assertEqual(unaccounted, [],
                         "这些 OID 既没有 MIB 原文，也没在 KNOWN_UNDOCUMENTED 里登记理由")

    def test_the_ladder_columns_are_traceable_to_the_bundled_mibs(self):
        """取数阶梯四级里，除 56813 那棵之外都必须能在原文里逐字找到。

        **这条是本文件存在的核心理由**：阶梯是 C2 采集实现的骨架，
        每一级的编号都必须能翻到 MIB 的某一行。
        """
        expected = {
            "1.3.6.1.2.1.17.7.1.2.2.1.2": "dot1qTpFdbPort",
            "1.3.6.1.2.1.17.4.3.1.2": "dot1dTpFdbPort",
            "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4": "hwDynFdbPort",
        }
        for oid, name in expected.items():
            with self.subTest(oid=oid):
                hit = self.index.get(oid)
                self.assertIsNotNone(hit, f"{oid} 在原文里找不到")
                self.assertEqual(hit[0][0], name)
                self.assertNotIn("ROOTS", hit[0][1],
                                 "根常量不算原文可核（AGENTS.md：OID 必须对着原文核）")

    def test_the_lldp_columns_are_now_resolvable_against_the_bundled_original(self):
        """LLDP 三列**必须能从 `vendor/mibs` 的原文里逐字找到，且不在例外表里**。

        这条断言的**方向在 2026-10-15 反过来了**：当时原文没落盘，断言它们「在例外表里」；
        当天从 IEEE 802.1 页取到 802.1AB-2005 的 LLDP-MIB 原文并落盘后，改成断言
        「**不再**是例外」。

        **为什么值得掉头一次**：LLDP 的列号 A6 只能反推，把列 4 当成了 `lldpRemPortId`
        （真身列 7），而**按错口径读会拿到 `lldpRemChassisIdSubtype` 的枚举 1–7——
        1–7 完全可以是一个合法的端口号，不报任何错**。有原文之后这种错就没法再发生了。

        反过来也守着：**原文被删或移位时这条会红**（`index` 里查不到 → 失败），
        而不是让代码继续拿反推的列号去读设备。
        """
        expected = {
            "1.0.8802.1.1.2.1.4.1.1.5": "lldpRemChassisId",
            "1.0.8802.1.1.2.1.4.1.1.7": "lldpRemPortId",
            "1.0.8802.1.1.2.1.4.1.1.9": "lldpRemSysName",
        }
        for oid, name in expected.items():
            with self.subTest(oid=oid):
                self.assertNotIn(oid, self.checker.KNOWN_UNDOCUMENTED,
                                 "原文已落盘，就不该再登记成「无原文」")
                hit = self.index.get(oid)
                self.assertIsNotNone(
                    hit, "LLDP-MIB 原文不在索引里了——"
                         "要么文件被删/移位，要么解析器读不动它，两种都要查")
                self.assertEqual(hit[0][0], name)
                self.assertEqual(hit[0][1], "LLDP-MIB",
                                 "依据必须是 LLDP-MIB 原文，不能是 ROOTS 常量")

    def test_the_entity_serial_columns_are_traceable_to_the_bundled_rfc4133(self):
        """整机序列号的四个 OID 必须能从落盘的 `ENTITY-MIB`（RFC 4133）原文里逐字解出。

        这是 2026-10-22 `switches.serial_number` 的取值骨架：chassis 行判据
        （`entPhysicalClass=3` 且无父）加 serial 列，四个 OID 一个都不许反推。
        **它们没有走过例外表**—— ENTITY-MIB 是有原文的标准 MIB，直接照 IF-MIB
        先例把 RFC 4133 抽了进来。对标准 MIB 登记例外等于把「可核」降级成
        「大概可核」，例外表是给 56813 那种真没有公开 MIB 的子树用的。
        反过来也守着：原文被删或移位时这条会红，而不是让代码继续拿反推的列号。
        """
        expected = {
            "1.3.6.1.2.1.47.1.1.1.1.2": "entPhysicalDescr",
            "1.3.6.1.2.1.47.1.1.1.1.4": "entPhysicalContainedIn",
            "1.3.6.1.2.1.47.1.1.1.1.5": "entPhysicalClass",
            "1.3.6.1.2.1.47.1.1.1.1.11": "entPhysicalSerialNum",
        }
        for oid, name in expected.items():
            with self.subTest(oid=oid):
                self.assertNotIn(oid, self.checker.KNOWN_UNDOCUMENTED,
                                 "有原文的标准 MIB 不要登记成例外")
                hit = self.index.get(oid)
                self.assertIsNotNone(hit, f"{oid} 在原文里找不到")
                self.assertEqual(hit[0][0], name)
                self.assertEqual(hit[0][1], "ENTITY-MIB",
                                 "依据必须是 ENTITY-MIB 原文（RFC 4133）")

    def test_the_load_columns_are_traceable_to_the_bundled_entity_extent_mib(self):
        """CPU / 内存两个叶子必须能从落盘的 `HUAWEI-ENTITY-EXTENT-MIB` 原文里逐字解出。

        2026-10-29 补这份原文之前，`hwEntityCpuUsage` / `hwEntityMemUsage` 在本仓库里
        **只算叶名线索**（Zabbix 模板里有这两个名字，但那是别人的模板，不是原文），
        按 AGENTS.md「OID 必须对着原文核」不许写进代码。补原文后 `resolve_oids.py`
        解出的列号是 5 / 7，`hwEntityStateEntry` 的 INDEX 是 `entPhysicalIndex`（单段）。

        **反过来也守着**：原文被删或列号变了，这条会红——不然代码会继续拿一个
        不能复核的数字去读设备，而读出来的值（0..100 的整数）看起来完全合理。
        """
        from netpulse.checks import HW_ENTITY_CPU_USAGE, HW_ENTITY_MEM_USAGE

        expected = {
            HW_ENTITY_CPU_USAGE: "hwEntityCpuUsage",
            HW_ENTITY_MEM_USAGE: "hwEntityMemUsage",
        }
        for oid, name in expected.items():
            with self.subTest(oid=oid):
                self.assertNotIn(oid, self.checker.KNOWN_UNDOCUMENTED,
                                 "原文已落盘，就不该登记成「无原文」")
                hit = self.index.get(oid)
                self.assertIsNotNone(hit, f"{oid} 在原文里找不到")
                self.assertEqual(hit[0][0], name)
                self.assertEqual(hit[0][1], "HUAWEI-ENTITY-EXTENT-MIB",
                                 "依据必须是 HUAWEI-ENTITY-EXTENT-MIB 原文，不能是 ROOTS 常量")

    def test_the_futurematrix_load_columns_are_registered_as_exceptions(self):
        """FutureMatrix（56813）的负载两列**必须留在例外表里**，不许变成「可核」。

        这条守的是方向：56813 没有公开 MIB，如果哪天有人给它编一份假的原文、
        或者把它从例外表挪走当成「可核」，`test_no_oid_is_unaccounted_for`
        会照样绿——**可核与不可核的区别就在这里**。
        依据是实测（全网 77 台归属扫描 + 三台真机与 CLI 对拍），写在
        `KNOWN_UNDOCUMENTED` 的说明里，不许只写「没有」。
        """
        from netpulse.checks import HW_ENTITY_CPU_USAGE_FM, HW_ENTITY_MEM_USAGE_FM

        for oid in (HW_ENTITY_CPU_USAGE_FM, HW_ENTITY_MEM_USAGE_FM):
            with self.subTest(oid=oid):
                self.assertIn(oid, self.checker.KNOWN_UNDOCUMENTED,
                              "56813 没有公开 MIB，必须登记成例外")
                self.assertGreater(len(self.checker.KNOWN_UNDOCUMENTED[oid]), 30,
                                   "例外理由要写清依据，不能只写名字")
                self.assertIsNone(self.index.get(oid),
                                  "原文里本来就没有 56813 的条目——出现了就说明索引里混进了别的东西")

    def test_every_exception_carries_a_reason_not_just_a_name(self):
        """例外表登记的是**为什么没有原文**，不是「暂时没查」。

        关键词表列的是「缺」的几种说法（含「没落盘」），因为理由的写法不该被
        一张固定词表绑死——**词表只用来挡住「只写名字」这种偷懒**。
        """
        missing_words = ("没有", "无公开", "没放", "缺", "没落盘", "未落盘", "拿不到")
        for oid, note in self.checker.KNOWN_UNDOCUMENTED.items():
            with self.subTest(oid=oid):
                self.assertGreater(len(note), 20, "理由太短，多半是没写")
                self.assertTrue(
                    any(word in note for word in missing_words),
                    f"{oid} 的理由里要说明缺什么：{note}")

    def test_each_remaining_exception_says_how_to_close_it(self):
        """剩下的例外**每条都要写清「永远关不掉」，或给出实测过的补齐办法**。

        **这是补原文换来的经验，两头都踩过**：

        - 只写「没有公开 MIB」而不说「那就没有办法」，
          下一个人会以为再等等就能补上；
        - 反过来把「补什么就能关」写成想当然，**本轮就差点发生**：
          `ifName` 那条我写「补 IF-MIB 原文即可」，
          **落盘后才发现光补文件不够**——本工具的 `ROOTS` 里有一条错常量在挡着。
          **所以「补什么就能关」必须是实测过的结论，不能是推断。**
        """
        unclosable = ["1.3.6.1.4.1.56813",
                      "1.3.6.1.4.1.56813.5.25.42.2.1.3.1.4",
                      "1.3.6.1.4.1.56813.5.25.42.1.1.1.3.1.2"]
        for oid in unclosable:
            with self.subTest(oid=oid):
                self.assertIn("没有公开 MIB", self.checker.KNOWN_UNDOCUMENTED[oid])
                self.assertNotIn("补齐办法", self.checker.KNOWN_UNDOCUMENTED[oid],
                                 "56813 没有公开 MIB，别写一个做不到的补齐办法")

    def test_the_interface_name_oid_is_now_resolvable_against_if_mib(self):
        """`ifName`（`1.3.6.1.2.1.31.1.1.1.1`）现在必须能从 `IF-MIB` 的原文里解出来。

        **这条断言是为了盯住那棵子树的位置**：`IF-MIB` 里
        `ifMIB ::= { mib-2 31 }` → `ifMIBObjects` → `ifXTable` → `ifXEntry` → `ifName`，
        所以 ifName 落在 `1.3.6.1.2.1.31` 下，**不在** `interfaces`（`1.3.6.1.2.1.2`）下。

        2026-10-15 之前 `resolve_oids.py` 的 `ROOTS` 里有一条**错的** `ifMIB`
        （值填成了 `1.3.6.1.2.1.2`），于是 `ifName` 被解成 `1.3.6.1.2.1.2.1.1.1.1`
        ——**读得出一个错的，比读不到更坏**，「读不到」会进例外表被人看见。
        错值当时没被发现，是因为 `IF-MIB` 没落盘，没有任何东西从那条链上解析。
        """
        oid = "1.3.6.1.2.1.31.1.1.1.1"
        self.assertNotIn(oid, self.checker.KNOWN_UNDOCUMENTED,
                         "IF-MIB 落盘后就不该再登记成「无原文」")
        hit = self.index.get(oid)
        self.assertIsNotNone(hit, "ifName 在原文里解不出来了——IF-MIB 被删/移位，或链条断了")
        self.assertEqual(hit[0][0], "ifName")
        self.assertEqual(hit[0][1], "IF-MIB")
        self.assertIsNone(self.index.get("1.3.6.1.2.1.2.1.1.1.1"),
                          "ifName 不该出现在 ifTable 子树下（那是错常量造成的结果）")

    def test_the_roots_constants_agree_with_the_bundled_originals(self):
        """`resolve_oids.py` 的 `ROOTS` 每一条，都必须**归入两类之一**：

        - **能比的就必须一致**（目录里有它自己的定义行）；
        - **比不了的必须写出为什么比不了**，且理由要具体到某个事实
          （「IP-MIB 没落盘」「原文写的是 `dot1dBridge` 不叫 `bridgeMIB`」），
          **不许写「暂时没查」这种话**。

        **为什么要有这条守卫**：本轮事故的直接成因是 `ROOTS` 里那条 `ifMIB`
        的值填错了（填成 `1.3.6.1.2.1.2`，那是 `interfaces`），
        把整棵 ifX 子树挪到了 ifTable 底下，`ifName` 被解成一个**看起来合法但错的** OID。
        而它上面的注释写着「已对着原文核过」——**那句话当时是假的**，
        因为 `IF-MIB` 没落盘，没有任何东西会从那条链上解析，错值永远走不到。
        **教训不是「以后小心点」，而是「没核过的事不要写成核过了」**：
        注释里的断言如果不成立，挡住的是别人去查。

        **新增一条 `ROOTS` 常量必须同时更新下面的清单**，
        否则这条断言会以「没归类」失败——**这是故意的**：
        新常量若没人交代它是「已核对」还是「没法核对」，就等于把一个未验证的断言放进来了。
        """
        resolver = self.checker.load_resolver()
        defs = self._raw_defs()
        checked, skipped = [], []
        for name, constant in resolver.ROOTS.items():
            if name in self.UNCOMPARABLE_ROOTS:
                with self.subTest(name=name):
                    reason = self.UNCOMPARABLE_ROOTS[name]
                    self.assertGreater(len(reason), 6,
                                       f"{name} 的「比不了」理由太短，多半是没写清")
                    # 自纠正：哪天目录里有了它的定义行、而且与常量一致，
                    # 就说明它已经能比了，**必须从 UNCOMPARABLE 里移走**，
                    # 否则这张表会变成「什么都能往里塞」的垃圾桶。
                    if name in defs:
                        derived = self._resolve_from_original(name)
                        self.assertNotEqual(
                            derived, resolver.ROOTS[name],
                            f"{name} 现在既在目录里有定义、又能与常量对上，"
                            f"请把它移出 UNCOMPARABLE_ROOTS 并开始逐条比对")
                skipped.append(name)
                continue
            with self.subTest(name=name):
                self.assertIn(name, defs,
                              f"ROOTS['{name}'] 在目录里没有定义行，"
                              f"请归入 UNCOMPARABLE_ROOTS 并写清为什么")
                self.assertEqual(self._resolve_from_original(name), constant,
                                 f"ROOTS['{name}'] 与原文不一致——"
                                 f"**读得出错的比读不到更坏**")
            checked.append(name)
        self.assertGreaterEqual(
            len(checked), 6,
            f"只比对了 {checked}：多数 ROOTS 仍无原文覆盖，"
            f"覆盖率在退步（不是错，但要知道）")

    # 比不了的常量，逐条写清**具体事实**。写「暂时没查」等于没写。
    UNCOMPARABLE_ROOTS = {
        "iso": "SMI 的根，目录里没有定义 iso 那一行的 MIB",
        "internet": "RFC1213-MIB 写的是 { iso org(3) dod(6) 1 }，"
                    "**本工具不认「名字(数字)」写法**（见 resolve_oids.py 的缺口注释）",
        "mgmt": "父级 internet 同上，属传导——**不是它自己有问题**",
        "experimental": "父级 internet 同上，属传导",
        "private": "父级 internet 同上，属传导",
        "ipMIB": "IP-MIB 没落盘；RFC1213-MIB 里这一节点叫 ip，不叫 ipMIB",
        "bridgeMIB": "BRIDGE-MIB 里这一节点叫 dot1dBridge，不叫 bridgeMIB",
        "snmpV2": "RFC1213-MIB 里这一节点叫 snmp，不叫 snmpV2；MIB-II v2 的树没落盘",
        "huawei": "HUAWEI-MIB 里**没有 huawei 自身的定义行**"
                  "（只有 huaweiMgmt / hwDatacomm 等子节点），"
                  "所以 2011 这个注册号在本目录里无处可核",
        "lldpMIB": "LLDP-MIB 写的是 { iso std(0) iso8802(8802) … }，"
                   "同样认不出「名字(数字)」——"
                   "**这条已由 test_lldp_columns 单独钉住**（原文锚点 + 常量两边比对）",
    }

    def _resolve_from_original(self, name: str) -> str | None:
        """只用 `vendor/mibs` 原文拼出 `name` 的 OID，**`name` 自己那一条不信常量**。

        做法：取 `defs[name]` 里记的**父引用原文**（如 `mib-2 31`），
        只对**父级**用正常解析（父级自己的正确性由它自己那条断言负责），
        再把子标识符接上去。

        **为什么不直接把 `ROOTS` 清空再解析**：那样连 `iso` / `mgmt` / `mib-2`
        这些基础锚点都解不出来（它们本身也是靠常量起步的），
        结果全表 `None`，测试只会说「不一致」，**说不出是哪条错**。
        第一版就是这么写的，被自己的断言当场抓住。
        """
        defs = self._raw_defs()
        parent_ref = defs[name][0]
        tokens = parent_ref.split()
        base = self.checker.load_resolver().resolve(tokens[0], defs)
        if not base:
            return None
        return base + "".join(f".{token}" for token in tokens[1:])

    def _raw_defs(self):
        if not hasattr(self, "_defs_cache"):
            self._defs_cache = self.checker.load_resolver().load()
        return self._defs_cache

    def test_pysnmp_cannot_load_these_text_mibs_and_the_readme_says_so(self):
        """锁定的 PySNMP **7.1.30** 加载不了本目录的纯文本 MIB —— `README.md` 必须这么写。

        **实测（本轮 2026-10-15 逐条查过，不是推测）**：

        1. `MibViewController()` 在这个版本**必须传 `mibBuilder`**，
           `README.md` 原来那句无参写法会直接 `TypeError`；
        2. `builder.add_mibdir` **在这个版本不存在**
           （`dir(pysnmp.smi.builder)` 里没有）；
        3. 即便改用正确的 `add_mib_sources(DirMibSource(...))`，
           `MibBuilder.load_modules()` 也**只加载 PySNMP 自带的 34 个模块**，
           本目录的文件一个都没进；
        4. 逐个 `load_module('LLDP-MIB')` 报
           `MibNotFoundError: MIB file "LLDP-MIB.py[co]" not found` ——
           因为这个版本的 `builder.SOURCE_SUFFIXES` **只有 Python 源码后缀**
           （Windows 轮子实测 `['.py', '.pyw']`；2026-10-28 迁到 Linux 后
           实测 `['.py']`——`importlib.machinery.SOURCE_SUFFIXES` 后缀
           `.pyw` 是 Windows 侧才有的），**它只认 Python 写的 MIB 模块，
           不认 `.mib` / `.txt`**，而本目录的文件是**无后缀**的原文。

        **所以「PySNMP 能加载本目录」是错的，而且不修也不会影响产品**：
        V7 §1.6 给 MIB 的用途只有一条——**解索引布局**，
        实际解析由本仓库的 `resolve_oids.py` 做（走纯文本，认得无后缀文件），
        **采集代码走数字 OID，从不加载 MIB**。

        这条测试盯两件事：① 上面第 4 条这个事实仍然成立（后缀要求没变）；
        ② `README.md` 里确实写着这件事——**文档跟着事实走，事实变了文档要变**。
        """
        from pysnmp.smi import builder
        # 断言的是**平台稳定的语义事实**：只认 Python 模块，绝不认 .mib/.txt。
        # 具体后缀集合随平台不同（Windows 是 ['.py','.pyw']，Linux 是 ['.py']），
        # 照原样硬编码会在迁移平台时红掉——2026-10-28 就是这么红的。
        suffixes = sorted(builder.SOURCE_SUFFIXES)
        self.assertTrue(".py" in suffixes and set(suffixes) <= {".py", ".pyw"},
                        "PySNMP 出现了预期之外的后缀：升级过 pysnmp，"
                        "README 的加载说明要重新核一遍")
        self.assertFalse({".mib", ".txt"} & set(suffixes),
                         "PySNMP 开始加载纯文本 MIB 了：V7 §1.6 的口径要重审")
        self.assertFalse(hasattr(builder, "add_mibdir"),
                         "pysnmp 又把 add_mibdir 加回来了？README 的说明要重新核一遍")
        readme = (ROOT / "vendor" / "mibs" / "README.md").read_text(encoding="utf-8")
        self.assertIn("SOURCE_SUFFIXES", readme,
                      "README 必须写明加载不了的原因（后缀要求），"
                      "否则下一个人还会照着老 API 试一遍")
        self.assertIn("resolve_oids.py", readme,
                      "README 要指明实际解析由本仓库的解析器做")

    def test_an_enterprise_number_is_never_treated_as_an_instance(self):
        """企业号**不是实例下标**：剥掉末段会让 `1.3.6.1.4.1.56813` 变成 `enterprises`
        而被误判成「原文可核」——那是凭空给一个没有 MIB 的企业号发通行证。
        """
        self.assertIsNone(self.checker.strip_instance("1.3.6.1.4.1.56813"))
        self.assertIsNone(self.checker.strip_instance("1.3.6.1.2.1.17.7.1.2.2.1.5"))
        self.assertEqual(self.checker.strip_instance("1.3.6.1.2.1.1.5.0"),
                         "1.3.6.1.2.1.1.5")

    def test_non_oid_literals_are_not_collected(self):
        """收集规则要挡掉 IP 与拼接后缀——第一版没收紧，凭空多出 6 条「未登记」。"""
        self.assertFalse(self.checker.looks_like_oid("127.0.0.1"))
        self.assertFalse(self.checker.looks_like_oid("5.25.42.2.1.3.1.4"))
        self.assertTrue(self.checker.looks_like_oid("1.3.6.1.2.1.17.4.3.1.2"))
        self.assertTrue(self.checker.looks_like_oid("1.0.8802.1.1.2.1.4.1.1.7"))

    def test_old_mib_sources_are_flagged_as_not_equally_authoritative(self):
        """「可核」≠「设备这么实现」——**老 MIB 的那部分要单独标出来**。

        `IF-MIB`（RFC 2863）落盘后，接口表那几列（`ifIndex` / `ifOperStatus` /
        `ifName`）的依据**从 1990 年代的 `RFC1213-MIB` 升到了 2000 年的 `IF-MIB`**——
        这是本轮补原文的实质收益，不只是多几行可查。

        **但 ARP 那一列仍在老 MIB 上**（`ipNetToMediaPhysAddress` 属于 IP-MIB / RFC 1213，
        IP-MIB 没落盘），所以 `SOURCE_CAVEATS` 里的 `RFC1213-MIB` 条目**必须留着**。
        **别因为「大部分升级了」就把整条 caveat 删掉**——
        那是把一个还存在的问题一起洗掉。
        """
        self.assertIn("RFC1213-MIB", self.checker.SOURCE_CAVEATS)
        arp = "1.3.6.1.2.1.4.22.1.2"
        self.assertEqual(self.index[arp][0][1], "RFC1213-MIB",
                         "ARP 的 MAC 列应当仍在老 MIB 上；"
                         "若哪天补了 IP-MIB，这里要改，同时可以收窄 caveat")
        self.assertIn("RFC1213-MIB", self.checker.SOURCE_CAVEATS)

    def test_the_interface_table_columns_come_from_if_mib_not_the_1990s_mib(self):
        """接口表那几列的依据必须是 `IF-MIB`，不能是 `RFC1213-MIB`。

        钉的是**依据升级**这件事本身：只写「可核」的话，
        没人看得出依据换过；而**依据从 1990 年代换成 2000 年，是有实际意义的**
        ——两者对 `ifType` / `ifSpeed` / `ifOperStatus` 的定义并不完全相同。
        """
        for oid, name in (("1.3.6.1.2.1.2.2.1.1", "ifIndex"),
                          ("1.3.6.1.2.1.2.2.1.8", "ifOperStatus"),
                          ("1.3.6.1.2.1.31.1.1.1.1", "ifName")):
            with self.subTest(oid=oid):
                hit = self.index.get(oid)
                self.assertIsNotNone(hit, f"{name} 在原文里找不到")
                self.assertEqual(hit[0][1], "IF-MIB")
        self.assertNotIn("IF-MIB", self.checker.SOURCE_CAVEATS,
                         "IF-MIB 是 2000 年的现行标准，没有「老 MIB」那种保留意见")


if __name__ == "__main__":
    unittest.main()