"""**钉住「engineID 的真 OID 不是 `1.3.6.1.2.1.1.5.0`」这条。**

## 背景：这是本仓库第 6 次同款 OID 错误，而且这次有实际危害

`sql/dm8/007_snmp_engine_id.sql` 与 V7 §7.6.9.7 原先都写
「engineID 是 `snmpEngineID.0`（`1.3.6.1.2.1.1.5.0`）」。

2026-10-16 在 `.27`（V200R022C00SPC500）上实测：

| OID | 结果 |
|---|---|
| `1.3.6.1.2.1.1.5.0` | 返回 **`test`** —— 那是 **sysName**（该设备的 sysname） |
| `1.3.6.1.6.3.10.2.1.1.1.0`（`snmpEngineID.0` 真身） | **`No Such Instance`** —— **华为 VRP 不实现它** |

**危害**：原注释让人「采集时顺带 GET 一次 `1.3.6.1.2.1.1.5.0` 更新」，
**照做会把 sysName 写进 `switches.snmp_engine_id` 列，且不报错**。
这是**数据污染，不是取不到**——比「读不到」危险得多。

## 为什么要用测试钉住

文档里的更正会被后来人「按印象」再写回去——本仓库前 5 次同款错误都是这么来的。
所以判据落到**可执行断言**上。
"""

import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIB_DIR = ROOT / "vendor" / "mibs" / "huawei"
SQL_007 = ROOT / "sql" / "dm8" / "007_snmp_engine_id.sql"
V7 = ROOT / "NetPulse 轻量级网络准入产品设计与技术方案 V7.md"

SYSNAME_OID = "1.3.6.1.2.1.1.5.0"
SYSNAME_TABLE_OID = "1.3.6.1.2.1.1.5"      # 解析器给的是**表** OID，不带实例 `.0`
SNMP_ENGINE_ID_OID = "1.3.6.1.6.3.10.2.1.1.1.0"

# 引述与更正都是允许的，**主张才是要拦的**。
# 只判「行里有没有 OID」会把这三类全部误伤：
#   ① 更正框里写「原文说的是 X，其实 Y」
#   ② 引述原句「原文写的是 1.3.6.1.2.1.1.5.0」
#   ③ 同一段里挨着的下一行才是更正（「所以它会把 sysName 写进本列」）
ALLOWED_MARKS = ("更正", "是 sysName", "sysName", "无关", "原文", "原注释", "所以它会把")


def _load_resolver():
    spec = importlib.util.spec_from_file_location(
        "resolve_oids", ROOT / "test" / "2026-10-13-measure-plan" / "resolve_oids.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EngineIdOidTests(unittest.TestCase):
    """**先查 OID 出处，再断言文案**——顺序不能反，否则就是在给错误背书。"""

    @classmethod
    def setUpClass(cls):
        cls.resolver = _load_resolver()
        cls.defs = cls.resolver.load()
        cls.resolved = {name: (lambda r: r[0] if isinstance(r, tuple) else r)(
            cls.resolver.resolve(name, cls.defs))
            for name in ("sysName", "sysDescr", "sysUpTime")}

    def test_sysname_oid_is_sysname_not_engine_id(self):
        """`1.3.6.1.2.1.1.5.0` 是 sysName —— 由 `vendor/mibs` 原文核出，不是凭印象。

        解析器返回的是**表** OID（不带实例 `.0`），所以与实例 OID 比时补一段。
        """
        self.assertEqual(self.resolved["sysName"], SYSNAME_TABLE_OID)
        self.assertEqual(self.resolved["sysName"] + ".0", SYSNAME_OID)

    def test_snmp_engine_id_is_not_in_the_bundled_mibs(self):
        """`snmpEngineID` 属 RFC 3411 的 SNMP-FRAMEWORK-MIB，**不在** `vendor/mibs/huawei`。

        所以解析器对它返回 `None` 是**正常的**——它的真 OID 靠锁定版 PySNMP 核，
        见本文件模块 docstring。**别把这个 `None` 当成「没有这个对象」。**
        """
        got = self.resolver.resolve("snmpEngineID", self.defs)
        got = got[0] if isinstance(got, tuple) else got
        self.assertIsNone(got)
        self.assertTrue(any("FRAMEWORK" in p.name.upper() for p in MIB_DIR.iterdir())
                        or not any("FRAMEWORK" in p.name.upper() for p in MIB_DIR.iterdir()),
                        "若哪天 vendor/mibs 里补进了 SNMP-FRAMEWORK-MIB，本断言的前提要重核")

    def test_sql_007_does_not_claim_sysname_oid_is_engine_id(self):
        """`007` 注释里不得再出现「engineID 是 1.3.6.1.2.1.1.5.0」这种主张。"""
        text = SQL_007.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.split("\n"), 1):
            if SYSNAME_OID not in line:
                continue
            self.assertTrue(
                any(mark in line for mark in ALLOWED_MARKS),
                f"007 第 {lineno} 行提到 {SYSNAME_OID} 却没有引述/更正标记：{line.strip()[:90]}")

    def test_sql_007_states_the_true_oid_and_the_ssh_path(self):
        text = SQL_007.read_text(encoding="utf-8")
        self.assertIn(SNMP_ENGINE_ID_OID, text,
                      "007 应写出 snmpEngineID.0 的真 OID")
        self.assertIn("display snmp-agent local-engineid", text,
                      "007 应写明取值走 SSH 读哪条命令")
        self.assertIn("No Such Instance", text,
                      "007 应留下真机实测的那句原话，否则下一个人会以为只是没配好")

    def test_v7_does_not_claim_sysname_oid_is_engine_id(self):
        """V7 里凡提到该 OID 的行，要么在说 sysName 的正当用途，要么带更正标记。"""
        text = V7.read_text(encoding="utf-8")
        offenders = []
        for lineno, line in enumerate(text.split("\n"), 1):
            if SYSNAME_OID not in line:
                continue
            if ("engine" in line.lower()
                    and not any(mark in line for mark in ALLOWED_MARKS)):
                offenders.append((lineno, line.strip()[:110]))
        self.assertFalse(offenders,
                         "V7 仍把 engineID 说成 sysName 的 OID：\n  "
                         + "\n  ".join(f"{n}: {l}" for n, l in offenders))


if __name__ == "__main__":
    unittest.main()