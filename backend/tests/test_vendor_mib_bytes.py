"""把「`vendor/mibs` 里的原文一个字都不改」变成 CI 可判的闸。

## 为什么要有这个

`vendor/mibs/README.md` 写着「这里只放原文，一个字都不改」，`.gitattributes` 里
`vendor/mibs/** -text` 也确实让 git **不碰**这些文件的字节 ——
但**两样东西都不阻止有人（或某个脚本）在工作区里改掉它们**，而且改了之后
`git diff` 照常显示、评审也未必看得出来。**承诺此前没有任何可核对物。**

现在基准钉在 `vendor/mibs/MANIFEST.sha256`（`sha256sum` 格式，可离线核对），本测试负责判：

- **内容变了** → 红（大概率是误改：格式化、CRLF 归一、编辑器自动修尾随空格）
- **新增了原文却没登记** → 红（新 MIB 必须先核来源再登记）
- **登记了但文件没了** → 红（删掉登记项不等于它没被用过）

## 直接复用生成器，不另抄一份定义

**「什么算原文」只应该有一处定义** —— 本测试 import
`test/2026-10-15-oid-closure/make_mib_manifest.py` 的 `originals()` / `MAINTAINED` /
`relative()` / `digest()`，而不是在测试里再写一遍过滤规则。
两边各写一份的话，改了其中一处就会出现「测试绿、清单漏」的空档，
**而这种空档恰恰是本仓库反复吃亏的那类**。

## 合法改动怎么办

改清单**不是**让测试变绿的按钮。流程在生成器的文档里：
① 确认是合法替换（来源/版本变了）而不是误改；② 把来源与 URL 记进 README；③ 记 CHANGELOG。
**三问答不上来就别写清单** —— 测试红的用意正是让你停在这里。
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "test" / "2026-10-15-oid-closure" / "make_mib_manifest.py"

# README 里明确「可对照上游」的四份 —— 它们的来源是 IEEE / rfc-editor / IANA 一手源，
# **登记在案是核对的前提**：没登记就等于没有比对基准。
DIRECT_FETCH = ("LLDP-MIB", "IF-MIB", "IANAifType-MIB", "IANA-ADDRESS-FAMILY-NUMBERS-MIB")


def load_generator():
    if not GENERATOR.exists():
        raise unittest.SkipTest(f"找不到清单生成器：{GENERATOR}")
    spec = importlib.util.spec_from_file_location("make_mib_manifest", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VendorMibBytesTests(unittest.TestCase):
    """`vendor/mibs` 原文的字节完整性（清单 `MANIFEST.sha256` 为唯一基准）。"""

    @classmethod
    def setUpClass(cls):
        cls.gen = load_generator()
        cls.recorded = cls.gen.load()
        cls.on_disk = {cls.gen.relative(path): cls.gen.digest(path)
                       for path in cls.gen.originals()}

    def test_the_manifest_exists_and_is_not_empty(self):
        """清单必须在，而且有条目 —— **空清单会让下面所有比对「自动通过」**。"""
        self.assertTrue(self.gen.MANIFEST.exists(),
                        "缺 vendor/mibs/MANIFEST.sha256 —— 运行 "
                        "test/2026-10-15-oid-closure/make_mib_manifest.py --write 生成")
        self.assertTrue(self.recorded,
                        f"{self.gen.MANIFEST.name} 解析出 0 条，比对等于没做")

    def test_every_original_is_registered_and_unchanged(self):
        """**逐份对哈希**：内容变了 / 没登记 / 登记了却不在，三种各报各的。

        三种情况的处置不一样，所以不能合成一句「哈希不符」：
        - 内容变了 → **先查是不是自己误改**（格式化、行尾、编辑器改尾随空格），
          大概率是误改；确属合法替换才走「README + CHANGELOG」流程更新清单；
        - 新增没登记 → 原文的来源与 URL 还没记，**先记再登记**；
        - 登记了文件没了 → 别直接删登记项，先确认没人引用。
        """
        missing = sorted(set(self.recorded) - set(self.on_disk))
        extra = sorted(set(self.on_disk) - set(self.recorded))
        changed = sorted(rel for rel in self.recorded
                         if rel in self.on_disk and self.recorded[rel] != self.on_disk[rel])
        detail = []
        for rel in changed:
            detail.append(f"内容变了: {rel}  清单 {self.recorded[rel][:16]}… "
                          f"磁盘 {self.on_disk[rel][:16]}…")
        for rel in extra:
            detail.append(f"新增未登记: {rel}")
        for rel in missing:
            detail.append(f"登记了但文件不在: {rel}")
        self.assertFalse(detail,
                         "vendor/mibs 原文与清单不一致：\n  " + "\n  ".join(detail) +
                         "\n  **不要为了让它变绿就改清单**（理由见 make_mib_manifest.py 文档）")

    def test_the_manifest_itself_is_lf(self):
        """清单必须是 LF —— `vendor/mibs/**` 是 `-text`，**git 不会替我们归一化**。

        本轮刚踩过同型坑：`write_text` 不传 `newline` 在 Windows 上写出 CRLF，
        而这个目录按 `-text` **原样进仓库**。清单一旦是 CRLF，
        `sha256sum -c` 会把行尾算进路径，**核对在别人机器上直接失败**。
        """
        self.assertNotIn(b"\r", self.gen.MANIFEST.read_bytes(),
                         "MANIFEST.sha256 含 CR —— 生成时没传 newline=\"\\n\"")

    def test_the_four_direct_fetch_mibs_are_registered(self):
        """README 点名「可对照上游」的四份**必须在清单里**。

        这四份的 sha256 曾只在拉取时打印出来 —— **能核对，但没有固定基准**，
        结果就是没人真去核。登记进清单后，离线一条命令就能比。
        """
        names = {Path(rel).name for rel in self.recorded}
        for wanted in DIRECT_FETCH:
            with self.subTest(mib=wanted):
                self.assertIn(wanted, names,
                              f"{wanted} 没登记进 MANIFEST.sha256 —— "
                              f"它的来源是上游一手源，本该最容易核对")

    def test_every_recorded_digest_is_well_formed(self):
        """清单里每条都得是 64 位小写十六进制 —— 格式坏了 `sha256sum -c` 会静默怪异。"""
        for rel, value in self.recorded.items():
            with self.subTest(entry=rel):
                self.assertEqual(len(value), 64, f"{rel} 的哈希长度不是 64 位")
                self.assertTrue(all(ch in "0123456789abcdef" for ch in value),
                                f"{rel} 的哈希不是小写十六进制：{value[:20]}…")


if __name__ == "__main__":
    unittest.main()
