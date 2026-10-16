"""并发敏感性对比：同一批台、同一参数，只改并发，看**单台**耗时有没有变慢。

## 为什么不能只看总墙钟

总墙钟变短**不能**证明并发可以加。它只说明"整体更快"，
而我们要问的是「**单台 T_snmp 有没有被并发挤慢**」——
被挤慢的话，测出来的 `Load` 就是乐观偏差，
拿它去替换 §2.5 的 `19.020` 会**悄悄低估真实负载**。

所以本脚本只比三样，全部**逐台**：

1. 每台 P95（主判据）
2. 未改动列的逐台耗时（排除「只有少数台被挤慢」）
3. 作废轮次（挤太狠会超时）

## 参照基准

| 名称 | 并发 | 轮数 | 列 |
|---|---|---|---|
| `_lcb0` | 3 | 3 | 7 |
| `_c12` | 12 | 3 | 7 |

**两轮的轮数与列必须一致**，只有并发不同 —— 否则比的是别的东西。
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
A_CLASS = HERE.parent / "2026-10-14-a-class-test-plan"

LOW = json.loads((A_CLASS / "a4_fleet_p95_lcb0.json").read_text(encoding="utf-8"))
HIGH = json.loads((A_CLASS / "a4_fleet_p95_c12.json").read_text(encoding="utf-8"))


def line(c: str = "=") -> None:
    print(c * 80)


def main() -> int:
    line()
    print("测量条件自证（并发以外的条件必须完全一致）")
    line()
    for name, d in (("低并发 _lcb0", LOW), ("高并发 _c12", HIGH)):
        print(f"  {name}: concurrency={d['concurrency']}  repeats={d['repeats']}  "
              f"timeout={d['snmp_timeout']}  retries={d['snmp_retries']}  "
              f"method={d['method']}  wall={d['wall_seconds']}s  "
              f"with_ifLastChange={d.get('with_if_last_change')}")
    for key in ("repeats", "snmp_timeout", "snmp_retries", "method",
                "with_if_last_change"):
        assert LOW[key] == HIGH[key], f"{key} 不一致，比的就不是并发了"
    assert LOW["concurrency"] != HIGH["concurrency"]
    print("  ✅ 并发是唯一变量")

    print()
    print(f"  墙钟 {LOW['wall_seconds']}s → {HIGH['wall_seconds']}s  "
          f"(加速 {(LOW['wall_seconds'] / HIGH['wall_seconds']):.2f}×，"
          f"并发比 {HIGH['concurrency'] / LOW['concurrency']:.0f}×)")

    lo = {s["id"]: s for s in LOW["switches"]}
    hi = {s["id"]: s for s in HIGH["switches"]}
    rows = []
    for sid in sorted(set(lo) & set(hi)):
        a, b = lo[sid].get("p95"), hi[sid].get("p95")
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a:
            rows.append((sid, a, b, (b - a) / a * 100))
    pcts = [r[3] for r in rows]

    print()
    line()
    print("① 逐台 P95（**主判据**）")
    line()
    print(f"  可比台数 {len(rows)}")
    print(f"  Δ% 中位 {statistics.median(pcts):+.2f}%  "
          f"区间 {min(pcts):+.1f}% … {max(pcts):+.1f}%")
    slower = sorted((r for r in rows if r[3] > 3), key=lambda x: -x[3])
    faster = sum(1 for r in rows if r[3] < -3)
    print(f"  变慢 >3% 的台：{len(slower)}   变快 <-3% 的台：{faster}   "
          f"其余在 ±3% 内：{len(rows) - len(slower) - faster}")
    for r in slower[:8]:
        print(f"    id={r[0]:<6} {r[1]:7.3f}s -> {r[2]:7.3f}s  ({r[3]:+.1f}%)")

    print()
    line()
    print("② 未改动列的逐台耗时中位（排除「只有少数台被挤慢」）")
    line()
    med_l = LOW["column_seconds_fleet_median"]
    med_h = HIGH["column_seconds_fleet_median"]
    deltas = []
    for label in med_l:
        if label not in med_h or not med_l[label]:
            continue
        pct = (med_h[label] / med_l[label] - 1) * 100
        deltas.append(abs(pct))
        print(f"    {label:<22} {med_l[label]:7.3f}s -> {med_h[label]:7.3f}s  "
              f"({pct:+6.1f}%)")
    print(f"\n    |Δ%| 中位 {statistics.median(deltas):.1f}%  最大 {max(deltas):.1f}%")

    print()
    line()
    print("③ 作废轮次（挤太狠会超时）")
    line()
    for name, d in (("低并发", LOW), ("高并发", HIGH)):
        rej = sum(len(s.get("rejected", [])) for s in d["switches"])
        print(f"  {name}: rejected={rej}  有有效样本 "
              f"{d['fleet']['with_valid_samples']}/{d['fleet']['total']}  "
              f"零有效 {d['fleet']['zero_valid']}")

    print()
    line()
    print("判定")
    line()
    med = statistics.median(pcts)
    if med <= 3 and max(deltas) <= 10:
        print("  ✅ 单台耗时无明显变化 → 并发可以加，**两口径同用新并发即可测增量**")
        print("     ⚠ 但更新 §2.5 的 Load 绝对值仍建议保留并发 3 的那一份做参照")
    elif med <= 5:
        print("  🟡 单台耗时略受影响（约 +%.0f%%）→ 可加并发测增量，"
              "但引用时必须连并发一起给" % med)
    else:
        print(f"  ❌ 单台耗时被明显拉慢（中位 +{med:.0f}%）→ **不可加并发**")
        print("     原因多半是出口链路或同一网段排队，不是设备侧被打爆")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())