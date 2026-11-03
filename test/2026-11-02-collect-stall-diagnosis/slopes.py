#!/usr/bin/env python3
"""只读：轮长/每台中位的多窗口线性斜率。**必须带截点**——原 NOTES 的四个数
（−0.453 / −2.222 / +2.078 / +24.018）在 CST 16:42:56 截点能逐字复现，
但不写截点就没人知道它们是哪一批数据。

顺带把「剔掉 drop/timeout 轮」的敏感性一起出：原表用的窗口含 12 个带 drop/timeout 的轮，
剔掉后 40 轮斜率由 −0.453 变 +0.209——**「不单调」的结论不受影响，但精确值不稳健**。

用法：
  ./backend/.venv/bin/python slopes.py --cutoff "2026-11-02 08:42:56.574558"
"""

import sys

from rounds_lib import (CST_OFFSET, banner, effective, is_dirty, median, parse_cutoff,
                        per_median, slope, windows)

WINDOWS = (40, 20, 15, 8)


def show(label: str, rounds) -> None:
    banner(label)
    print(f"窗口 {windows(rounds)}  n={len(rounds)}")
    for n in WINDOWS:
        w = rounds[-n:]
        if len(w) < 2:
            continue
        ds = slope([r["dur"] for r in w])
        ms = slope([per_median(r) for r in w])
        print(f"  最近 {n:>2} 轮：轮长斜率 {ds:+7.3f} 秒/轮   每台中位斜率 {ms:+7.3f} 秒/轮")
    clean = [r for r in rounds if not is_dirty(r)]
    print(f"  —— 剔除带 drop/timeout 的轮之后（剔了 {len(rounds) - len(clean)} 个，"
          f"剩 {len(clean)} 个）——")
    for n in WINDOWS:
        w = clean[-n:]
        if len(w) < 2:
            continue
        print(f"  最近 {n:>2} 轮：轮长斜率 {slope([r['dur'] for r in w]):+7.3f} 秒/轮")
    meds = [per_median(r) for r in rounds]
    meds = [m for m in meds if m is not None]
    print(f"  轮长中位 {median([r['dur'] for r in rounds]):.1f}s  "
          f"每台中位跨轮范围 {min(meds):.3f}~{max(meds):.3f}s")


if __name__ == "__main__":
    cut = parse_cutoff(sys.argv, default="2026-11-02 08:42:56.574558")
    show(f"截点 UTC {cut} = CST {cut + CST_OFFSET}", effective(cut, tail=40))
    latest = effective()
    show("全表最新（NOTES 写作之后的数据也含在内）", latest[-40:])
