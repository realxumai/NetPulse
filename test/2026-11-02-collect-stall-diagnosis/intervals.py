#!/usr/bin/env python3
"""只读：轮间隔分布。**中位数与众数分开报**——原 NOTES 把 300 秒写成「中位」，
实测中位是 344.5 秒（40 轮）/ 350 秒（43 轮），300 是众数。

300/450 这两个峰来自 `collect_shell.py:82` 的轮次锁 TTL=`max(180, 2×P)=300` 秒：
锁到期的那次 tick 抢到就是 300 秒，差一点没抢到就顺延到 450 秒。
所以「实际节奏由轮长决定」只说了一半，**它同时被轮次锁租约量化**，与重叠是同一个缺陷。

用法：
  ./backend/.venv/bin/python intervals.py --cutoff "2026-11-02 08:42:56.574558" --n 40
"""

import sys
from collections import Counter
from datetime import timedelta

from rounds_lib import (CST_OFFSET, banner, effective, median, parse_cutoff, windows)

BUCKET = 15  # 与 P 同量级的桶

if __name__ == "__main__":
    cut = parse_cutoff(sys.argv, default="2026-11-02 08:42:56.574558")
    n = 40
    for i, item in enumerate(sys.argv):
        if item == "--n" and i + 1 < len(sys.argv):
            n = int(sys.argv[i + 1])
    rounds = effective(cut, tail=n)
    banner(f"轮间隔 截点 UTC {cut} = CST {cut + CST_OFFSET}   {windows(rounds)}  n={len(rounds)}")
    ints = [(b["started"] - a["started"]).total_seconds() for a, b in zip(rounds, rounds[1:])]
    med = median(ints)
    mode, cnt = Counter(int(x) for x in ints).most_common(1)[0]
    print(f"  中位 {med:.1f} 秒   众数 {mode} 秒（出现 {cnt} 次）   "
          f"均值 {sum(ints) / len(ints):.1f} 秒   范围 {min(ints):.0f}~{max(ints):.0f} 秒")
    near300 = sum(1 for x in ints if 295 <= x <= 305)
    near450 = sum(1 for x in ints if 440 <= x <= 455)
    print(f"  ≈300 秒 {near300} 个（隔一次 tick 真跑）  ≈450 秒 {near450} 个（隔两次）  "
          f"其他 {len(ints) - near300 - near450} 个")
    print("  → 所以「beat 每投三次只有一次真跑」不普遍成立：300 秒档是隔一次，450 秒档才是隔两次。")
    hist = Counter(int(x // BUCKET) * BUCKET for x in ints)
    for lo in sorted(hist):
        bar = "#" * hist[lo]
        print(f"    {lo:>5}-{lo + BUCKET:<5} {hist[lo]:>3}  {bar}")
    big = [(a["id"], b["id"], (b["started"] - a["started"]).total_seconds())
           for a, b in zip(rounds, rounds[1:]) if (b["started"] - a["started"]) > timedelta(minutes=20)]
    if big:
        print("  异常长间隔（>20 分钟，逐条要归因，不要当中位数忽略）：")
        for a, b, sec in big:
            print(f"    {a} -> {b} 间隔 {sec / 60:.1f} 分钟")
