#!/usr/bin/env python3
"""只读：**全量**扫轮次锁重叠。原诊断没有这个能力——「一次 161 秒」是人工挑对看出来的，
按统一口径重算同一批数据是 19 次、最大 190.6 秒。三种配对口径一起出。

用法：
  ./backend/.venv/bin/python overlap_scan.py                      # 默认三个历史截点
  ./backend/.venv/bin/python overlap_scan.py --cutoff "2026-11-02 08:42:56.574558"
"""

import sys
from datetime import datetime, timedelta

from rounds_lib import (banner, effective, overlaps, parse_cutoff, peak_concurrency,
                        windows, CST_OFFSET)

# 三个截点都有历史意义（UTC naive）：
#   05:55             = CST 13:55，试点留档「5 轮/最大 111 秒」的那个窗口
#   08:42:56.574558   = CST 16:42:56，NOTES 斜率表用的 40 轮窗口右端
#   09:30             = CST 17:30，NOTES 写作时刻
DEFAULT_CUTOFFS = {
    "CST 13:55（试点窗口）": datetime(2026, 11, 2, 5, 55),
    "CST 16:42:56（NOTES 斜率窗口）": datetime(2026, 11, 2, 8, 42, 56, 574558),
    "CST 17:30（NOTES 写作时刻）": datetime(2026, 11, 2, 9, 30),
}


def cst(dt: datetime) -> str:
    return f"{dt + CST_OFFSET:%H:%M:%S}"


def report(label: str, rounds) -> None:
    banner(label)
    print(f"窗口 {windows(rounds)}  n={len(rounds)}")
    byid = {r["id"]: r for r in rounds}
    for mode, name in (("adjacent", "相邻有效轮（主口径）"),
                       ("anypair", "任一对"),
                       ("byid", "连续 id（严格下界）")):
        ov = overlaps(rounds, mode)
        biggest = max((x[2] for x in ov), default=0.0)
        print(f"  {name:<22} 重叠 {len(ov):>2} 次  最大 {biggest:>6.1f} 秒")
        if mode == "adjacent" and ov:
            for a, b, sec in sorted(ov, key=lambda x: -x[2])[:5]:
                r = byid[a]
                end = r["started"] + timedelta(seconds=r["dur"])
                print(f"      {a}->{b} 前轮 CST {cst(r['started'])} dur={r['dur']:.1f}s "
                      f"止 CST {cst(end)} | 后轮 CST {cst(byid[b]['started'])} "
                      f"| 重叠 {sec:.1f}s | 后轮 counts={byid[b]['counts']}")
    print(f"  峰值同时在跑 = {peak_concurrency(rounds)} 轮")


if __name__ == "__main__":
    given = parse_cutoff(sys.argv)
    if given:
        report(f"自定义截点 UTC {given}", effective(given, tail=40))
    else:
        for label, cut in DEFAULT_CUTOFFS.items():
            report(label, effective(cut, tail=40))
        banner("全量有效轮（含 NOTES 写作之后的轮次）")
        al = effective()
        print(f"有效轮总数 {len(al)}，窗口 {windows(al)}")
        ov = overlaps(al)
        print(f"  相邻有效轮重叠 {len(ov)} 次  "
              f"最大 {max((x[2] for x in ov), default=0.0):.1f} 秒")
        print(f"  峰值同时在跑 = {peak_concurrency(al)} 轮")
