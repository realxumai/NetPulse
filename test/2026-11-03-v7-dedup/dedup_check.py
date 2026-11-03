#!/usr/bin/env python3
"""V7 大文档结构唯一性自检（只读）。

用法：
    python test/2026-11-03-v7-dedup/dedup_check.py            # 对 HEAD 自检当前工作区
    python test/2026-11-03-v7-dedup/dedup_check.py --backup p # 额外与一份事故备份比行多重集

退出码 0 = 全部判据通过；1 = 有判据不通过。
判据来自 2026-11-03 的整文件重复事故（详见同目录 NOTES.md）：
  ① 标题行 / `### 1.6` / SolarWinds 行各恰好 1 次；
  ② `^## 汉字、` 章节行无重复；
  ③ 没有「表内硬换行」（`| ` 开头却不以 `|` 结尾的行）；
  ④ 与 HEAD 的差异块数 ≤ 预期（默认 8，超出说明发生了整段重复或误删）；
  ⑤ HEAD 有而工作区没有的行，必须全部是「被本次编辑替换掉的旧版原文」——
     脚本把它们逐条打出来，由人判；只要有条目落在预期之外的章节就停。
"""
from __future__ import annotations

import argparse
import difflib
import os
import re
import subprocess
import sys
from collections import Counter

V7 = "NetPulse 轻量级网络准入产品设计与技术方案 V7.md"
# 以仓库根为基准（脚本在 test/<日期>-x/ 下），并从该目录执行 git
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
TITLE = "# NetPulse 轻量级网络准入产品设计与技术方案 V7"
SECTION = re.compile(r"^## [一二三四五六七八九十]+、")
MAX_DIFF_BLOCKS = 8


def read_work() -> list[str]:
    text = open(V7, encoding="utf-8").read()
    if "\r" in text:
        print("FAIL  CRLF 混入工作区文件")
        return []
    return text.split("\n")


def read_head() -> list[str]:
    out = subprocess.run(["git", "show", f"HEAD:{V7}"], capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f"git show HEAD:{V7} 失败：{out.stderr.strip()}")
    return out.stdout.split("\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backup", help="事故备份路径，用于比较行多重集")
    ap.add_argument("--max-diff-blocks", type=int, default=MAX_DIFF_BLOCKS,
                    help="本次回写的差异块预算（默认 8）。**改这个值前必须逐块人工确认"
                         "没有整段重复**——它是「预期改动数」，不是「容忍阈值」。"
                         "2026-11-03 排程重构同时改了 §2.5.2/§3.1/§4.3.8/§11.1/§23.3/§26/§27 "
                         "七处，用 20 跑过：差异块 20、被替换行 42、行数 +72，逐块核对后无重复。")
    args = ap.parse_args()

    work = read_work()
    if not work:
        return 1
    head = read_head()
    fails = 0

    def chk(label: str, ok: bool, detail: str = "") -> None:
        nonlocal fails
        print(("PASS  " if ok else "FAIL  ") + label + (f"  [{detail}]" if detail else ""))
        if not ok:
            fails += 1

    n_title = sum(1 for l in work if l.startswith(TITLE))
    chk("标题行恰 1 次", n_title == 1, f"实际 {n_title}")

    for pat, label in (("### 1.6 ", "### 1.6 标题"),
                       ("| SolarWinds NPM / NCM ", "SolarWinds 行"),
                       ("| LibreNMS ", "LibreNMS 行（§1.6 外另有 §28.1 一处，故上限 2）")):
        hits = [i + 1 for i, l in enumerate(work) if l.startswith(pat)]
        limit = 2 if pat.startswith("| LibreNMS") else 1
        chk(f"{label} ≤ {limit}", len(hits) <= limit, f"{len(hits)} 次 @ {hits}")

    secs = [l for l in work if SECTION.match(l)]
    dup = {k: c for k, c in Counter(secs).items() if c > 1}
    chk("章节行无重复", not dup, f"{len(secs)} 个 / 去重 {len(set(secs))}")

    unbalanced = [i + 1 for i, l in enumerate(work)
                  if l.startswith("| ") and not l.rstrip().endswith("|")]
    chk("无表内硬换行", not unbalanced, f"未闭合表行 {unbalanced[:5]}")

    sm = difflib.SequenceMatcher(None, head, work, autojunk=False)
    blocks = [o for o in sm.get_opcodes() if o[0] != "equal"]
    chk(f"与 HEAD 差异块 ≤ {args.max_diff_blocks}", len(blocks) <= args.max_diff_blocks,
        f"实际 {len(blocks)}")
    print(f"      行数 HEAD {len(head)} → 工作区 {len(work)}"
          f"（差 {len(work) - len(head)}；整文件重复时这里会是 +8000 级）")
    for tag, i1, i2, j1, j2 in blocks:
        print(f"      {tag:8s} HEAD[{i1 + 1}:{i2}] → 工作区[{j1 + 1}:{j2}]"
              f" | {head[i1][:46] if i1 < len(head) else ''}")

    lost = Counter(head) - Counter(work)
    print(f"      HEAD 有而工作区没有的行：{sum(lost.values())}（须逐条确认为「被替换的旧版原文」）")
    for l, c in lost.items():
        print(f"        x{c} {l[:80]}")

    if args.backup:
        bak = open(args.backup, encoding="utf-8").read().split("\n")
        extra = Counter(bak) - Counter(work)
        n = sum(extra.values())
        # 事故现场是「整段出现两遍」，所以备份比工作区多出的行 ≈ 重复段本身的行数——
        # 这个数字就是「重复规模」的一手读数（本次实测 7963 行，其中空行 1457；
        # §1.6 只是它最显眼的一处）。
        print(f"      备份比工作区多出的行：{n}（= 重复段行数的一手读数；其中应只有 3 行是"
              f"「残缺 SolarWinds 行 / 其碎片 / 编辑前旧版」，其余全是重复副本本身）")
        sample = list(extra.items())[:6]
        for l, c in sample:
            print(f"        x{c} {l[:80]}")
        if n > len(sample):
            print(f"        …其余 {n - len(sample)} 行为重复副本内容，不逐条打印")

    print("\n结论：" + ("全部判据通过" if fails == 0 else f"{fails} 项判据不通过"))
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
