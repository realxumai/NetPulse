"""第三批 Load 汇总（2026-10-17，E1）。**每个数都由原始 `samples` 现算。**

## 为什么不抄表

CHANGELOG 2026-10-16 记过一次教训：「数字是照着表抄的，没回头看公式」，
把 `W_rec = max(1, ceil(Load/0.7))` 写成 `ceil(19.020)=20`。
**本脚本对拍两套实现**：① 用 `samples` 现场按 nearest-rank 算 P95；
② 与采集脚本自己写的 `p95` 字段比对。两边不一致就报错，不出结论。

## 口径（V7 §2.5，2026-10-16 两步拍板定案）

- 统计量保 **P95**，nearest-rank `ceil(0.95·n)`
- `Load(P) = Σ(P95_i) / P`
- `W_rec = max(1, ceil(Load / 0.7))`，`/0.7` 是占用率目标 70%
- `S = Load × P / W_rec`
- 建议值取 **K=3 批的中位数**，并同时给 min / 中位 / max
- 慢台 = `该台 P95 > 2 × 本批全网 P95 中位数`（自洽判据，
  **不写 `> 30 秒` 那种换网络规模就失效的绝对阈值**）
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
CUR = ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95e1_20261017.json"
OUT = ROOT / "test" / "2026-10-17-port-ge09" / "e1_load_summary.json"

# 两批旧数据（标签, Load, ΣT_p95, 慢台数, 作废轮, P95中位, max）—— 只作并排对照
# ⚠ 慢台数是 `test/2026-10-17-p0-plan/design_numbers.py` 的原始输出（判据 `P95 > 2 × 本批中位`），
#   **不是手填的**。第一版这里把 A4′ 填成 13 台，与该脚本的 27 台不符，已改正。
OLD = [
    ("A4'   2026-10-15", 19.020, 1141.20, 27, 25, 4.27, 55.67),
    ("10-16 2026-10-16", 10.034, 602.05, 16, 2, 4.26, 47.98),
]


def p95_nearest_rank(values: list[float]) -> float:
    """nearest-rank：第 `ceil(0.95·n)` 位（1-based）。**这是「每台那个数的 P95」。**"""
    s = sorted(values)
    return s[max(1, math.ceil(0.95 * len(s))) - 1]


def median(values: list[float]) -> float:
    """普通中位数。**这是「全网逐台 P95 的中位」。**

    ⚠ **与 `p95_nearest_rank` 是两件事，混用过一次。**
    第一版拿 `p95_nearest_rank(p95s)` 当「全网 P95 中位数」，
    77 台时它取排序后的**第 74 位**（38.388s）而不是**第 39 位**（4.64s）——
    **差一个数量级**，于是慢台阈值变成 76.776s、算出「慢台 0 台」，
    而同一批日志里明明有 2875 的 74.58s。**这个错差点让一个自相矛盾的结论通过。**

    **判别办法**：采集脚本自己输出的「中位 4.64s」与本脚本若不一致，
    先怀疑自己用错统计量，别急着怀疑数据。
    """
    s = sorted(values)
    n = len(s)
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2.0


def w_rec(load: float) -> int:
    """`W_rec = max(1, ceil(Load / 0.7))`。**别写成 `ceil(Load)`**（2026-10-16 踩过）。"""
    return max(1, math.ceil(load / 0.7))


def main() -> int:
    data = json.loads(CUR.read_text(encoding="utf-8"))
    devices = data["switches"]

    rows = []
    mismatch = []
    for d in devices:
        mine = p95_nearest_rank(d["samples"])
        theirs = d["p95"]
        if abs(mine - theirs) > 0.005:
            mismatch.append((d["id"], mine, theirs))
        rows.append({
            "id": d["id"], "model": d.get("model"), "tier": d.get("tier"),
            "valid": d.get("valid"), "p95_mine": mine, "p95_script": theirs,
            "median": d["median"], "max": d["max"],
            "abandoned": d.get("abandoned", False),
            "lldp_failures": d.get("lldp_failures", 0),
            "mac_source_mismatch": d.get("mac_source_mismatch", False),
            "rejected": len(d.get("rejected") or []),
        })

    if mismatch:
        print("!! P95 两套实现不一致，先查探针，不出结论：")
        for m in mismatch[:10]:
            print("   ", m)
        return 1

    p95s = [r["p95_mine"] for r in rows]
    total = sum(p95s)
    fleet_median = median(p95s)               # 全网逐台 P95 的**中位数**
    slow_threshold = 2 * fleet_median
    slow = [r for r in rows if r["p95_mine"] > slow_threshold]
    short = [r for r in rows if r["valid"] and r["valid"] < 20]
    rejected_rounds = sum(r["rejected"] for r in rows)
    abandoned = [r for r in rows if r["abandoned"]]
    src_mismatch = [r for r in rows if r["mac_source_mismatch"]]

    load60 = total / 60.0
    summary = {
        "batch": "E1 / 2026-10-17",
        "wall_seconds": data["wall_seconds"],
        "repeats": data["repeats"], "concurrency": data["concurrency"],
        "method": data["method"], "snmp_timeout": data["snmp_timeout"],
        "snmp_retries": data["snmp_retries"],
        "with_if_last_change": data["with_if_last_change"],
        "devices_with_valid_samples": len(rows),
        "sum_p95": round(total, 2),
        "p95_median_of_fleet": round(fleet_median, 3),
        "p95_min": round(min(p95s), 3), "p95_max": round(max(p95s), 3),
        "slow_threshold": round(slow_threshold, 3), "slow_count": len(slow),
        "rejected_rounds": rejected_rounds, "abandoned_devices": len(abandoned),
        "devices_short_of_20": [[r["id"], r["valid"]] for r in short],
        "mac_source_mismatch_ids": [r["id"] for r in src_mismatch],
        "load_P60": round(load60, 3),
        "w_rec_P60": w_rec(load60),
        "S_P60": round(load60 * 60 / w_rec(load60), 1),
    }

    print("=" * 74)
    print(f"第三批（E1 / 2026-10-17）  墙钟 {data['wall_seconds']/60:.1f} 分钟  "
          f"{len(rows)} 台 × {data['repeats']} 轮  并发 {data['concurrency']}  "
          f"超时 {data['snmp_timeout']}/{data['snmp_retries']}  含 ifLastChange={data['with_if_last_change']}")
    print(f"ΣT_p95 = {summary['sum_p95']}s   （两套实现逐台一致，{len(rows)}/{len(rows)} 通过）")
    print(f"逐台 P95：最小 {summary['p95_min']}s   中位 {summary['p95_median_of_fleet']}s   最大 {summary['p95_max']}s")
    print(f"慢台（P95 > 2 × {summary['p95_median_of_fleet']} = {summary['slow_threshold']}s）：**{len(slow)} 台**")
    print(f"作废轮次 {rejected_rounds}  整台作废 {len(abandoned)}  未满 20 轮的台 {len(short)}")
    print(f"Load(P=60) = ΣT_p95/60 = {total:.2f}/60 = **{summary['load_P60']}**")
    print(f"W_rec = ceil({summary['load_P60']}/0.7) = **{summary['w_rec_P60']}**   "
          f"S = Load×60/W_rec = {summary['S_P60']}s（占用 {summary['S_P60']/60*100:.0f}%）")
    print("=" * 74)

    print("\n三批并排：")
    hdr = f"{'批次':<18}{'Load(60)':>10}{'ΣT_p95':>10}{'慢台':>7}{'作废轮':>8}{'P95中位':>9}{'max':>8}{'W_rec':>8}"
    print(hdr)
    for label, ld, tt, sl, rj, md, mx in OLD:
        print(f"{label:<18}{ld:>10.3f}{tt:>10.2f}{sl:>7}{rj:>8}{md:>9.2f}{mx:>8.2f}{w_rec(ld):>8}")
    print(f"{'E1   2026-10-17':<18}{load60:>10.3f}{total:>10.2f}{len(slow):>7}{rejected_rounds:>8}"
          f"{fleet_median:>9.2f}{max(p95s):>8.2f}{w_rec(load60):>8}")

    loads = sorted([OLD[0][1], OLD[1][1], load60])
    print(f"\nK=3 批 Load(60)：min {loads[0]:.3f}   中位 {loads[1]:.3f}   max {loads[2]:.3f}   "
          f"极差倍数 {loads[2]/loads[0]:.2f}×")
    # ⚠ **`Load(P) = ΣT_p95 / P`，而 ΣT_p95 与 P 无关** —— 所以 P 越大 Load **越小**。
    #   第一版写成 `mid * p / 60`（P=90 得 19.215），方向反了。
    #   对照既有容量表那行 `Load(90) = 19.020 × 60 / 90 = 12.680`，正是 `× 60 / P`。
    for p in (60, 90, 180):
        ld = total / p                       # 直接由 ΣT_p95 现算，不经二次换算
        wr = w_rec(ld)
        print(f"  P={p:<4} Load=ΣT_p95/{p}={ld:.3f}  W_rec=ceil({ld:.3f}/0.7)={wr:<3} "
              f"S=Load×{p}/W_rec={ld*p/wr:.1f}s（占用 {ld*p/wr/p*100:.0f}%）")

    if src_mismatch:
        print(f"\n库内 mac_source 与实测不符：{sorted(r['id'] for r in src_mismatch)}"
              f"（副产物，不写库）")
    lldp_bad = [r for r in rows if r["lldp_failures"]]
    if lldp_bad:
        print(f"LLDP 通道有失败轮次的台：{[(r['id'], r['lldp_failures']) for r in lldp_bad]}（不作废整轮）")

    OUT.write_text(json.dumps({"summary": summary,
                               "per_device": sorted(rows, key=lambda r: -r["p95_mine"]),
                               "old_batches": OLD}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n落盘: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())