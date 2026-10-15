"""把 2026-10-15 采样产物的一致性钉成单测：**样本落盘了，但会不会骗人，是另一回事。**

## 为什么要有这个

采样产物是「一堆同名模式的 JSON」，文件名只有 `<轮次戳>-<id>.json`，
**不带组、不带私有根、不带判据**。本轮就出现过一次真实事故：
`20261015-112809` 那 22 份采的是 **2011** 设备，却因为采集脚本把私有子树根
**硬编码成 56813**，文件里的 `group` 也写着 `"56813"`、私有列全是 0 行 ——
**将来有人只看这两点，就会写成「22 台 56813 设备没有私有 FDB 表」**。

所以落盘这件事本身要被检查：
- 每轮样本的**自称组**必须与**实际用的私有子树企业号**一致；
- 整轮私有列 0 行必须**显式标记**为 `valid: false`，否则审计脚本退出码非零；
- 每份样本必须带四个判据字段（`completed` / `stop_reason` / `method` / `oid_base`）
  与 `timing`，**缺了就没法区分「残表」与「整表」**。

**检查逻辑复用 `audit_saved_samples.py`，不在这里重写一遍**——
那份脚本的输出（逐轮台数与判定）就是本测试的判据。
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAMPLING = ROOT / "test" / "2026-10-15-56813-sampling"
RAW = SAMPLING / "raw"
AUDIT = SAMPLING / "audit_saved_samples.py"


def run_audit() -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(AUDIT)],
        capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))


class SavedSampleTests(unittest.TestCase):
    """2026-10-15 采样产物的落盘一致性。"""

    @classmethod
    def setUpClass(cls):
        cls.samples = sorted(RAW.glob("*.json"))
        cls.audit = run_audit()

    def test_samples_are_on_disk(self):
        """两轮主证据必须在盘上：56813 组 50 台、2011 组 22 台。"""
        self.assertGreaterEqual(len(self.samples), 72,
                                "样本少于 72 份 —— 主证据轮次没落全")
        groups = {}
        for path in self.samples:
            sample = json.loads(path.read_text(encoding="utf-8"))
            if sample.get("valid") is False:
                continue
            groups.setdefault(sample.get("group"), 0)
            groups[sample["group"]] += 1
        self.assertGreaterEqual(groups.get("56813", 0), 50)
        self.assertGreaterEqual(groups.get("2011", 0), 22)

    def test_the_audit_finds_nothing_that_would_mislead(self):
        """审计脚本退出码必须为 0 —— **有会误导人的产物没被标记时就非零**。

        这条是本文件的重点：它把「样本会不会骗人」变成 CI 可判的闸。
        事故那一轮已被 `mark_invalid_round.py` 就地标成 `valid: false`，
        所以现在应当通过；**将来谁再写一个只跑一次、产物与字段不一致的采集脚本，这里会红。**
        """
        self.assertEqual(self.audit.returncode, 0,
                         "审计脚本报告有会误导人的样本：\n" + self.audit.stdout)

    def test_every_sample_carries_the_four_judgement_fields(self):
        """**每份样本的每一列都要带四个判据字段**，缺一份就不合格。

        理由与 `snmp_walk` 那个返回值一样：**残表和「表就这么小」在数据上长得一模一样**，
        只有 `completed` / `stop_reason` 能区分。不带判据的样本，
        将来一定会被人当成「设备就这么多 MAC」。
        """
        need_column = ("completed", "stop_reason", "method", "oid_base")
        need_top = ("source", "identity", "timing", "columns", "group")
        for path in self.samples:
            with self.subTest(sample=path.name):
                sample = json.loads(path.read_text(encoding="utf-8"))
                for key in need_top:
                    self.assertIn(key, sample, f"{path.name} 缺顶层字段 {key}")
                self.assertEqual(sample["source"].get("kind"), "real",
                                 f"{path.name} 的 source.kind 不是 real")
                for name, column in sample["columns"].items():
                    for key in need_column:
                        self.assertIn(key, column,
                                      f"{path.name} 的列 {name} 缺判据字段 {key}")

    def test_generated_artifacts_are_lf(self):
        """本工作区**自产的文件一律 LF**，出现 CR 就红。

        `* text=auto eol=lf` 只保证**入库**时归一化，**工作区里的文件照样可以是 CRLF**
        —— 于是 `git diff` 干净、按字节校验行尾的脚本却报错，两边不一致时
        会白花一次排查。本轮就真发生过：`Path.write_text()` 默认走 `open(mode="w")`，
        Windows 上把 `\n` 翻成 `\r\n`，**158 份样本全变 CRLF**（根因已在写出口补
        `newline="\n"`，存量由 `normalize_line_endings.py` 归一）。

        **`vendor/mibs/` 不在本测试范围内**：那边按 `.gitattributes` 的 `vendor/mibs/** -text`
        保留下载时的字节，`IANA-ADDRESS-FAMILY-NUMBERS-MIB` 本来就带 CRLF，是原文的一部分。
        「自产的必须是 LF」和「取回的必须原样」是两条相反的规则，**别搞混**。
        """
        scanned = 0
        for base in (SAMPLING, ROOT / "backend" / "tests" / "fixtures"):
            for path in sorted(base.rglob("*")):
                if not path.is_file():
                    continue
                # **`.pyc` 要跳过**：字节码里出现 `0x0D` 是完全正常的
                # （本轮实测 oid-closure 下唯一「含 CR 的文件」就是 `.pyc`），
                # 不跳过这条测试会因为一个缓存文件而时红时绿。
                if "__pycache__" in path.parts:
                    continue
                scanned += 1
                with self.subTest(file=str(path.relative_to(ROOT))):
                    self.assertNotIn(
                        b"\r", path.read_bytes(),
                        f"{path.name} 含 CR —— 自产文件必须 LF，"
                        f"检查写文件的地方有没有传 newline 参数")
        self.assertGreater(scanned, 100, "扫描到的文件太少，路径可能写错了")

    def test_the_invalid_round_is_marked_not_deleted(self):
        """那一轮**必须还在盘上、且带 `valid: false`**。

        **删掉是错的**：它里面的标准表列仍然有效（与私有根无关），
        而且它是「错误怎么发生的」的唯一实物证据。
        **不标记也是错的**：文件里的 `group` 与私有列行数会一起把人带偏。
        """
        marked = [p for p in self.samples
                  if json.loads(p.read_text(encoding="utf-8")).get("valid") is False]
        self.assertTrue(marked, "找不到被标记为无效的样本 —— "
                                "要么被删了（错），要么标记丢了（更错）")
        for path in marked:
            sample = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("invalid_reason", sample)
            self.assertIn("探针", sample["invalid_reason"],
                          "无效理由必须说清是探针的错，不是设备的问题")

    def test_stale_samples_are_flagged_and_excluded_by_the_comparison(self):
        """读间隔 > 阈值的样本必须标 `stale`，且判据里 `usable=False`。

        **老化 300 秒**：间隔过长时老化造成的差异会被误读成「布局不同」，
        所以这类样本只能留档、不能参与结论。
        """
        stale = 0
        for path in self.samples:
            sample = json.loads(path.read_text(encoding="utf-8"))
            if not sample["timing"].get("stale"):
                continue
            stale += 1
            verdict_path = SAMPLING / "compare" / path.name
            if not verdict_path.exists():
                continue
            verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
            self.assertFalse(verdict["usable"],
                             f"{path.name} 标了 stale，判据里却仍判 usable")


if __name__ == "__main__":
    unittest.main()
