"""查 A4 的产物里有没有「空表 walk 时长」—— E2 到底还需不需要连设备采。

台账 `test/2026-10-14-gap-list/NOTES.md` 的 E2 写着「数据散在 B4 与 A 类探测里，
**从没按这个口径记过**」。但 A4 是**全网 77 台 × 20 轮、逐列计时**的产物，
取数阶梯第①级（Q-BRIDGE `dot1qTpFdbPort`）在全网恒返回**空表** ——
如果 A4 记了这一列每轮的秒数，**E2 就是纯离线统计题，不用再连设备。**

本脚本只读 `a4_fleet_p95.json`，回答两问：
1. 逐台明细的结构是什么？（**先看样例再写解析** —— 上一版按
   `{列名: {rows, seconds}}` 的想象去匹配，于是报「没找到 rows=0」，
   又一次「找不到就当成数据不存在」。真结构是
   `column_seconds = {列名: [20 轮秒数]}` + `column_rows = {列名: [行数]}`）
2. `① Q-BRIDGE` 的行数是否恒为 0、其秒数的中位/P95/最大是多少 → 判 E2 可否离线闭合。

本脚本只读文件，不连任何设备。
"""

from __future__ import annotations

import collections
import json
import statistics
from pathlib import Path

A4 = Path(__file__).resolve().parents[2] / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95.json"
QBRIDGE = "① Q-BRIDGE"


def main() -> int:
    if not A4.exists():
        print("★ A4 产物不存在：", A4)
        return 1
    data = json.loads(A4.read_text(encoding="utf-8"))

    print("=== A4 的列级全网中位耗时 ===")
    for col, secs in data.get("column_seconds_fleet_median", {}).items():
        print(f"    {col:<20} {secs}")

    switches = data.get("switches", [])
    print(f"\n=== 逐台明细：{len(switches)} 台 ===")
    if not switches:
        print("★ 没有逐台明细")
        return 1

    # 结构样例（第一版就是没看这个才解析错的）
    first = switches[0]
    print("  顶层键:", list(first))
    print("  column_seconds 样例:", {k: f"[{len(v)} 轮]" for k, v in (first.get("column_seconds") or {}).items()})
    print("  column_rows 样例:", (first.get("column_rows") or {}))

    per_column: dict[str, list[float]] = collections.defaultdict(list)
    rows_seen: dict[str, set[int]] = collections.defaultdict(set)
    for sw in switches:
        for name, values in (sw.get("column_seconds") or {}).items():
            if isinstance(values, list):
                per_column[name].extend(float(v) for v in values if isinstance(v, (int, float)))
        for name, values in (sw.get("column_rows") or {}).items():
            if isinstance(values, list):
                rows_seen[name].update(int(v) for v in values if isinstance(v, (int, float)))

    print("\n=== 逐列聚合（A4 全网 77 台 × 20 轮，按列汇总）===")
    for name in sorted(per_column):
        values = sorted(per_column[name])
        row_info = "/".join(str(r) for r in sorted(rows_seen.get(name, set()))[:5]) or "?"
        p95 = values[min(len(values) - 1, int(len(values) * 0.95))]
        print(f"    {name:<16} n={len(values):5d} 行数=[{row_info}] "
              f"中位={statistics.median(values):.3f}s P95={p95:.3f}s 最大={values[-1]:.3f}s")

    values = sorted(per_column.get(QBRIDGE, []))
    row_vals = rows_seen.get(QBRIDGE, set())
    print()
    if values and row_vals == {0}:
        p95 = values[min(len(values) - 1, int(len(values) * 0.95))]
        print(f"★ **{QBRIDGE} 行数恒为 0（空表），逐轮耗时 n={len(values)}**："
              f"中位 {statistics.median(values):.3f}s / P95 {p95:.3f}s / 最大 {values[-1]:.3f}s")
        print("  → **E2「空表 walk 时长」可离线闭合**：空表样本就躺在 A4 产物里，不需要连设备。")
        print("  → 台账 E2「从没按这个口径记过」的判断**已过时**，把口径补上即可。")
        return 0
    if values:
        print(f"★ {QBRIDGE}: n={len(values)} 行数集合={sorted(row_vals)} —— "
              "**不满足「行数恒 0」**，E2 不能直接用这份产物闭合。")
        return 1
    print(f"★ {QBRIDGE} 没有任何逐轮耗时记录 —— E2 仍需连设备补采（每台 1 列、约 0.2 秒）。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
