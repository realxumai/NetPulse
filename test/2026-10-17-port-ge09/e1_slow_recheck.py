"""三批慢台数在**统一判据**下重算 —— 查一个数字矛盾。

## 为什么查

CHANGELOG 2026-10-16 记：「慢台 **27 台** vs **13 台**，`2880` 由 55.67s 变 4.15s」
（这句描述的是 A4′ 与 10-16 的对比，27 对应 Load 更低的 10-16 那批）。

但 `wizard.slow_devices` 按定案判据（`P95 > 2 × 本批中位`）现算出来是：
**A4′ 27 台、10-16 16 台**。**27 台同时出现在两批上，对不上。**

两个可能：① 当年用的是**绝对阈值**（如 `> 30 秒`）而不是定案后的相对阈值；
② CHANGELOG 把两批的数记反了。**不查就不知道是哪一种**，而这两个数都被写进了 §2.5 的推理。

## 本脚本

对三批统一用 `slow = P95 > 2 × 本批 P95 中位数` 重算，并**同时给出 `> 30 秒` 的绝对阈值结果**，
好看出历史记录到底用的是哪一个。
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {
    "A4′ 2026-10-15": ROOT / "backend" / "tests" / "fixtures" / "perf_per_device.json",
    "10-16 2026-10-16": ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95_lcb20.json",
    "E1   2026-10-17": ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95e1_20261017.json",
}


def nearest_rank_p95(values: list[float]) -> float:
    s = sorted(values)
    return s[max(1, math.ceil(0.95 * len(s))) - 1]


def p95_of(path: Path) -> dict[int, float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "switches" in data:                       # a4 原生产物：现算
        out = {}
        for item in data["switches"]:
            samples = [float(v) for v in item.get("samples") or []]
            if samples:
                out[int(item["id"])] = nearest_rank_p95(samples)
        return out
    prime = data.get("a4_prime") or {}            # 固化夹具：直接读 p95
    return {int(i["id"]): float(i["p95"]) for i in prime.get("devices") or []
            if i.get("p95") is not None}


def main() -> None:
    print(f"{'批次':<18}{'台数':>5}{'中位':>8}{'阈值2x':>9}{'慢台(相对)':>12}"
          f"{'慢台(>30s)':>12}{'ΣT_p95':>10}{'Load':>9}")
    print("-" * 88)
    results = {}
    for label, path in SOURCES.items():
        if not path.is_file():
            print(f"{label:<18}（文件不存在，跳过）")
            continue
        p95 = p95_of(path)
        total = sum(p95.values())
        mid = statistics.median(p95.values())
        rel = [k for k, v in p95.items() if v > 2 * mid]
        abs30 = [k for k, v in p95.items() if v > 30.0]
        results[label] = dict(n=len(p95), mid=mid, rel=len(rel), abs30=len(abs30),
                              total=total, load=total / 60.0)
        print(f"{label:<18}{len(p95):>5}{mid:>8.2f}{2*mid:>9.2f}{len(rel):>12}"
              f"{len(abs30):>12}{total:>10.2f}{total/60.0:>9.3f}")

    print("\n对照 CHANGELOG 2026-10-16 的记法：「慢台 27 台 vs 13 台」：")
    for label, r in results.items():
        print(f"  {label:<18} 相对判据={r['rel']:>3} 台   绝对 >30s={r['abs30']:>3} 台")

    print("\n逐台并排（只列任一批进入慢台集合的）：")
    table = {}
    for label, path in SOURCES.items():
        if path.is_file():
            table[label] = p95_of(path)
    ids = sorted(set().union(*[set(v) for v in table.values()]),
                 key=lambda i: -max(v.get(i, 0) for v in table.values()))
    print(f"{'id':>6}" + "".join(f"{lab.split()[0]:>12}" for lab in table))
    slow_any = [i for i in ids
                if any(v[i] > 2 * statistics.median(v.values()) for v in table.values())]
    for i in slow_any:
        marks = ""
        for lab, v in table.items():
            if i not in v:
                continue
            if v[i] > 2 * statistics.median(v.values()):
                marks += "*"
            else:
                marks += " "
        print(f"{i:>6}" + "".join(f"{table[lab].get(i, 0):>11.2f}{marks[0] if lab == list(table)[0] else '':>1}"
                                 for lab in table))
    print("（* 表示该批里它属于慢台；列与列的 * 互不相同，所以这里只看逐台 P95 的量级）")


if __name__ == "__main__":
    main()