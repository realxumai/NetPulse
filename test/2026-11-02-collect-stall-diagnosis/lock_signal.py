#!/usr/bin/env python3
"""只读：轮长波动的**候选成因**逐个分组。替代原 `tier_cost.py` + `side_cost.py`
（后者整段读的是 `record_round` 从不写的 `message["side"]`，已作废）。

四组分箱：本轮 T4 台数 / 旁路列总工时 / 是否与下一轮重叠 / `drop` 台数。

对原 NOTES 的两处更正在这里出证据：
1. 原文按「本轮**有没有** T4」分组（26 轮 vs 17 轮）。77 台错峰之下几乎每轮都含 T4，
   这个分组反映的是时间/阶段而不是档位负载，属**弱代理**；本脚本改按「T4 台数」分箱。
2. 原文排除了档位/锁降级/并发退化三项就收口，**漏了「重叠/锁竞争」这个第四候选**——
   而它自己在结论四里已经找到 19 次重叠、后轮 27 个 `drop`。

用法：
  ./backend/.venv/bin/python lock_signal.py --cutoff "2026-11-02 08:42:56.574558"
"""

import sys
from datetime import timedelta

from rounds_lib import (CST_OFFSET, banner, effective, median, parse_cutoff,
                        per_switch_secs, windows)


def t4_count(r) -> int:
    tiers = r["side_tiers"] or {}
    return sum(1 for v in tiers.values() if isinstance(v, (list, tuple)) and "T4" in v)


def side_secs(r) -> float:
    tot = 0.0
    for val in (r["per"] or {}).values():
        if isinstance(val, dict):
            tot += val.get("side") or 0
    return tot


def drop_count(r) -> int:
    return int(r["counts"].get("drop") or 0)


def grouped(rows, key, edges, label):
    banner(label)
    print("  区间              轮数   轮长中位   每台合计中位")
    for lo, hi in edges:
        w = [r for r in rows if lo <= key(r) < hi]
        if not w:
            print(f"  [{lo:>4},{hi:<4})    {0:>4}        -            -")
            continue
        sums = [sum(per_switch_secs(r)) for r in w]
        print(f"  [{lo:>4},{hi:<4})    {len(w):>4}   "
              f"{median([r['dur'] for r in w]):>8.1f}s   {median(sums):>10.1f}s")


if __name__ == "__main__":
    cut = parse_cutoff(sys.argv, default="2026-11-02 08:42:56.574558")
    rounds = effective(cut, tail=40)
    banner(f"截点 UTC {cut} = CST {cut + CST_OFFSET}   {windows(rounds)}  n={len(rounds)}")

    overlapped = []
    for a, b in zip(rounds, rounds[1:]):
        if b["started"] < a["started"] + timedelta(seconds=a["dur"]):
            overlapped.append(a["id"])
    print(f"  与下一轮重叠的轮：{len(overlapped)} / {len(rounds)}  "
          f"（id: {sorted(overlapped)}）")

    def flag(r):
        return 1 if r["id"] in overlapped else 0

    grouped(rounds, flag, [(0, 1), (1, 2)], "按「是否与下一轮重叠」（第四候选成因）")
    grouped(rounds, t4_count, [(0, 1), (1, 3), (3, 99)], "按本轮 T4 台数（取代「有没有 T4」）")
    grouped(rounds, drop_count, [(0, 1), (1, 5), (5, 99)], "按 drop 台数（per-host 锁被占的直接后果）")
    # 旁路列总工时的分箱按本窗口四分位现算——写死阈值会全落在一个桶里（实测全 >700），
    # 「一张只有非空的表」携带不了任何信息。
    sw = sorted(int(side_secs(r)) for r in rounds)
    q1, q3 = sw[len(sw) // 4], sw[len(sw) * 3 // 4]
    grouped(rounds, lambda r: int(side_secs(r)),
            [(0, q1), (q1, q3), (q3, 10 ** 9)],
            f"按旁路列总工时（四分位现算：q1={q1} q3={q3}）")

    banner("原文那句「并发没退化 → 不是池子卡住」为什么不成立")
    print("  并发 = 每台合计 ÷ 轮长。重叠轮的每台合计与轮长**同时变大**，比值仍≈W；")
    print("  所以这个指标结构上就接近 W=19，无法区分「每台本身慢」与「重叠把它拖慢」。")
    print("  能区分的只有 drop 台数与重叠标志——上面两张分箱表就是它。")
    print("\n  ⚠ 内生性警告：「是否与下一轮重叠」本身是轮长的函数（轮长 > 300 秒才会重叠），")
    print("    所以这张表**只能证「不能排除重叠」，不能证「重叠导致变慢」**。")
    print("    要定因果得做对照实验（同一批设备、租约加长到 > 实测轮长上界，再看轮长分布是否收敛），")
    print("    按 AGENTS 属 §十五 实测项，实测前不得写成确定值。")
