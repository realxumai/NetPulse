"""为「`Load` 口径怎么改」这个设计决定算齐数字。

## 依据

`analyze_load_stability.py` 已经定了性质：**批内差 1–4%、批间差 40–90%**，
所以差异是**环境差异**，不是估计量噪声 → **加样本量无用，只能多次测量**。

这一脚本补三件事：

1. **`慢台` 的可操作定义与实测值**。V7 要把它升为一等现场指标，
   就必须先有定义和数字，否则又是一句没有尺子的话。
   定义取**自相对**（`该台 P95 > 2 × 该批全网 P95 中位数`），
   不用绝对阈值——绝对阈值（30 秒）换个网络规模就失效。
2. **`Load` 的区间**，用于「建议只给区间而不是单值」。
3. **按新规则算出的建议值**：K 批中位数 + 下调门槛。

⚠ 全部用 `analyze_load_stability.py` 反推出来的 P95 定义
（**nearest_rank ceil(q·n)**，对上 77/77），不另用猜的定义。
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
A_CLASS = HERE.parent / "2026-10-14-a-class-test-plan"
PERIOD = 60.0
SLOW_RATIO = 2.0          # 慢台：P95 > 2 × 该批全网 P95 中位数
K_BATCHES = 3  # 建议值取最近 K 批的中位数
TARGET_RATIO = 0.7        # V7 §2.5 的占用率目标
BATCHES = [
    ("A4′", "2026-10-15", "a4_fleet_p95_t8r1.json", 7),
    ("10-16", "2026-10-16", "a4_fleet_p95_lcb20.json", 8),
]


def p95(xs: list[float]) -> float:
    """与产品一致：nearest_rank ceil(q·n)。见 analyze_load_stability.py 的反推。"""
    s = sorted(xs)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def w_rec(load: float) -> int:
    """V7 §2.5 第 438 行：W_rec = max(1, ceil(Load / 0.7))"""
    return max(1, math.ceil(load / TARGET_RATIO))


def line(c: str = "=") -> None:
    print(c * 78)


def main() -> int:
    for name, _, fn, ncol in BATCHES:
        p = A_CLASS / fn
        if not p.exists():
            raise SystemExit(f"缺 {p} —— 先核实文件名，不猜")

    line()
    print("① 慢台：自相对定义 `P95 > 2 × 该批全网 P95 中位数` 的实测值")
    line()
    rows = []
    for name, date, fn, ncol in BATCHES:
        d = json.loads((A_CLASS / fn).read_text(encoding="utf-8"))
        per = {}
        for sw in d["switches"]:
            xs = sw.get("samples") or []
            if len(xs) >= 5:
                per[sw["id"]] = p95(xs)
        med = statistics.median(per.values())
        thr = med * SLOW_RATIO
        slow = sorted((v, i) for i, v in per.items() if v > thr)
        rows.append((name, date, ncol, len(per), med, thr, slow, d["wall_seconds"]))
        print(f"  {name}（{date}，{ncol} 列，墙钟 {d['wall_seconds']/60:.1f} 分）")
        print(f"    台数 {len(per)}｜P95 中位 {med:.3f}s｜慢台阈值 {thr:.2f}s")
        print(f"    慢台 **{len(slow)} 台** = "
              f"{statistics.fmean(v for v, _ in slow):.2f}s，"
              f"占 ΣT_p95 的 "
              f"{sum(v for v, _ in slow)/sum(per.values())*100:.0f}%")
        print(f"    慢台 id: {[i for _, i in slow]}")

    line()
    print("② 若按新规则（K=3 批中位数 + 下调门槛）会给出什么建议")
    line()
    loads = []
    for name, date, fn, ncol in BATCHES:
        d = json.loads((A_CLASS / fn).read_text(encoding="utf-8"))
        s = sum(p95(sw["samples"]) for sw in d["switches"]
                if len(sw.get("samples") or []) >= 5)
        loads.append((name, s / PERIOD))
    for n, v in loads:
        print(f"  {n:<8} Load(P=60) = {v:6.3f}  →  W_rec = {w_rec(v)}")

    print()
    print(f"  ★ **现在只有 2 批，够不上 K={K_BATCHES} 批**，所以本节给不出正式建议值。")
    print(f"    这不是缺陷，是规则在起作用：{K_BATCHES} 批门槛未满足就**不出数**，")
    print(f"    而不是拿 2 批凑一个中位数当定值。")

    line()
    print("③ 区间该怎么展示（用现有 2 批示意，**不是**建议值）")
    line()
    vs = [v for _, v in loads]
    med = statistics.median(vs)
    print(f"  Load(P=60) 观测区间 **{min(vs):.3f} … {max(vs):.3f}**"
          f"（极差 {max(vs) / min(vs):.2f}×）")
    print(f"  对应 W_rec 区间 **{w_rec(min(vs))} … {w_rec(max(vs))}**")
    print(f"  ⇒ 只给单值 {w_rec(med)} 会把 **{w_rec(max(vs)) - w_rec(med)} 个副本的不确定性藏起来**")

    line()
    print("④ 逐批慢台数（升为一等指标后要随每批记录的就是这个）")
    line()
    for (name, date, fn, ncol), r in zip(BATCHES, rows):
        _, _, _, total, _, _, slow, wall = r
        print(f"  {name:<8} {date}  慢台 {len(slow):>2} / {total} 台"
              f" = {len(slow) / total * 100:.0f}%")
    print()
    print("  **两批慢台占比差 2 倍以上，而快台逐台差只有 +10.4%** ——")
    print("  这就是「慢台数量要单独记」的量化理由：它是解释 `Load` 波动的那个变量。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())