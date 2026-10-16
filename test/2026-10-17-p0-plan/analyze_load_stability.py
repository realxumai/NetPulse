"""离线判定：`Load` 在批次间差 47%，到底是**估计量噪声**还是**环境差异**？

## 为什么这个问题决定处方

两份产物都是 20 轮，但 `Load` 差了 47%（`19.020` vs `10.034`），
而**中位数几乎没动**（4.27 → 4.26）。处方取决于差在哪一层：

| 若差在 | 含义 | 处方 |
|---|---|---|
| **估计量噪声**（n=20 太少，尾部在样本间乱跳） | 单批不可信，样本加多就好 | 加样本量 / 加批次 |
| **环境差异**（当天网络整体更差） | 样本加多也没用，两批各自内部是自洽的 | **只能多次测量取中位数**，且必须承认区间宽 |

**这两种都指向「多次测量」，但只有第二种说明「加样本量也没用」。**
分不清就开跑下一轮，是拿 45 分钟换一个已经能离线得到的答案。

## 口径必须与产品一致，否则是在比两样东西

先**反推**产品 `p95` 字段的定义（试几种候选，看哪个能复现存储值），
再用它算 `Load`。若反推不出来，**这一节就停在这里** ——
拿一个猜的定义去比较，比不比更糟。

## 判定用的三个量

1. **批内**：把每批切成前 10 轮 / 后 10 轮，算两次 `Load`。
   批内差 ≈ **估计量噪声**（同一批内环境相对恒定）。
2. **批间**：两批各自的 `Load` 之差。批间差 − 批内差 ≈ **环境差异**。
3. **逐轮截面**：每轮取全网中位与全网总和，看坏轮是否**在时间上聚集**。
   若第 5 轮和第 15 轮集体变慢，那是时间段效应，任何单批单值都会踩到。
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

# ★ 候选批次。**文件名必须先核实**，不靠印象 —— 见 `discover()`。
FILES = {
    "A4′ 10-15 (7 列)": "a4_fleet_p95_t8r1.json",
    "10-16 (8 列)": "a4_fleet_p95_lcb20.json",
}


def line(c: str = "=") -> None:
    print(c * 78)


def discover() -> dict[str, Path]:
    """先列出候选文件并确认存在，再决定用哪两个。"""
    for f in FILES.values():
        p = A_CLASS / f
        if not p.exists():
            raise SystemExit(f"缺文件 {p} —— 先核实文件名，不猜")
    return {k: A_CLASS / v for k, v in FILES.items()}


# ---------------------------------------------------------------- P95 定义反推
def cand_nearest_rank(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[max(0, math.ceil(q * len(s)) - 1)]


def cand_index(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * (len(s) - 1)))]


def cand_interp(xs: list[float], q: float) -> float:
    s = sorted(xs)
    if len(s) == 1:
        return s[0]
    pos = q * (len(s) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    return s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (pos - lo)


CANDIDATES = {
    "nearest_rank ceil(q*n)": cand_nearest_rank,
    "index int(q*(n-1))": cand_index,
    "linear interp": cand_interp,
}


def resolve_p95() -> tuple[str, object]:
    """反推产品用的 P95 定义。**复现不了就报错退出，不拿猜的定义继续。**"""
    d = json.loads((A_CLASS / FILES["10-16 (8 列)"]).read_text(encoding="utf-8"))
    checked = 0
    winners: dict[str, int] = {}
    for s in d["switches"]:
        xs = s.get("samples") or []
        stored = s.get("p95")
        if len(xs) < 5 or not isinstance(stored, (int, float)):
            continue
        checked += 1
        for name, fn in CANDIDATES.items():
            if abs(fn(xs, 0.95) - float(stored)) < 5e-9:
                winners[name] = winners.get(name, 0) + 1
    if not checked:
        raise SystemExit("没有可用来反推的样本")
    best = max(winners, key=lambda k: winners[k])
    print(f"  用 {checked} 台反推：{winners}")
    if winners[best] < checked * 0.98:
        raise SystemExit(f"没有候选能复现产品的 p95（最好的只对上 {winners[best]}/{checked}）")
    print(f"  ★ 产品 P95 定义 = **{best}**（对上 {winners[best]}/{checked}）")
    return best, CANDIDATES[best]


def stats_by_stat(samples: list[float], p95fn) -> dict[str, float]:
    s = sorted(samples)
    n = len(s)
    trimmed = s[1:-1] if n >= 3 else s  # 掐头去尾各一个
    return {
        "P95（现行）": p95fn(s, 0.95),
        "P50（中位）": statistics.median(s),
        "P90": p95fn(s, 0.90),
        "掐尾均值": statistics.fmean(trimmed),
        "均值": statistics.fmean(s),
    }


def load_of(batch: dict, p95fn) -> dict[str, float]:
    out: dict[str, list[float]] = {}
    for sw in batch["switches"]:
        xs = sw.get("samples") or []
        if len(xs) < 5:
            continue
        for k, v in stats_by_stat(xs, p95fn).items():
            out.setdefault(k, []).append(v)
    return {k: sum(v) / PERIOD for k, v in out.items()}


def main() -> int:
    paths = discover()
    name, p95fn = resolve_p95()

    batches = {k: json.loads(p.read_text(encoding="utf-8")) for k, p in paths.items()}
    for k, d in batches.items():
        print(f"  {k}: repeats={d['repeats']} concurrency={d['concurrency']} "
              f"timeout={d['snmp_timeout']} retries={d['snmp_retries']} "
              f"wall={d['wall_seconds']}s ifLastChange={d.get('with_if_last_change')}")

    line()
    print("① 逐批 Load：换成不同统计量之后，批间差还剩多少")
    line()
    full = {k: load_of(d, p95fn) for k, d in batches.items()}
    (k1, k2) = list(batches)
    print(f"{'统计量':<14}{k1:>16}{k2:>14}{'批间差':>12}{'相对差':>9}")
    for stat in full[k1]:
        a, b = full[k1][stat], full[k2][stat]
        print(f"{stat:<14}{a:>16.3f}{b:>14.3f}{a - b:>12.3f}"
              f"{(a / b - 1) * 100:>8.1f}%")

    line()
    print("② 批内差（每批切前 10 轮 / 后 10 轮）—— 这是**估计量噪声**的量级")
    line()
    halves: dict[str, dict[str, dict[str, float]]] = {}
    for k, d in batches.items():
        halves[k] = {}
        for tag, sl in (("前10轮", slice(0, 10)), ("后10轮", slice(10, 20))):
            sub = {**d, "switches": [{**sw, "samples": (sw.get("samples") or [])[sl]}
                                     for sw in d["switches"]]}
            halves[k][tag] = load_of(sub, p95fn)
    print(f"{'统计量':<14}" + "".join(f"{k + ' 前10':>22}" for k in batches))
    for stat in full[k1]:
        cells = ""
        for k in batches:
            a, b = halves[k]["前10轮"][stat], halves[k]["后10轮"][stat]
            cells += f"  {a:8.3f} /{b:8.3f} ({abs(a-b)/((a+b)/2)*100:4.1f}%)"
        print(f"{stat:<14}{cells}")

    line()
    print("③ 逐轮截面：坏轮在时间上聚集吗（每轮全网中位 / 全网总和，秒）")
    line()
    for k, d in batches.items():
        per_round: list[list[float]] = [[] for _ in range(d["repeats"])]
        for sw in d["switches"]:
            for i, v in enumerate(sw.get("samples") or []):
                if i < d["repeats"]:
                    per_round[i].append(float(v))
        meds = [statistics.median(v) for v in per_round if v]
        tots = [sum(v) for v in per_round if v]
        print(f"  {k}")
        print(f"    逐轮全网中位: {' '.join(f'{x:.1f}' for x in meds)}")
        print(f"    逐轮全网总和: {' '.join(f'{x:.0f}' for x in tots)}")
        # 最差一轮相对最好一轮
        lo, hi = min(tots), max(tots)
        worst = tots.index(hi) + 1
        print(f"    总和 最小 {lo:.0f} / 最大 {hi:.0f}（第 {worst} 轮），"
              f"波动 {(hi/lo-1)*100:.0f}%")
        med_of_tots = statistics.median(tots)
        print(f"    20 轮总和的中位 {med_of_tots:.0f}；"
              f"若误取单轮最大值当 Load 则 {(max(tots)/PERIOD):.2f}，"
              f"误取中位则 {(med_of_tots/PERIOD):.2f}")

    line()
    print("④ ★ 判定：换哪个统计量，批间差最小")
    line()
    best = min(full[k1], key=lambda s: abs(full[k1][s] - full[k2][s])
               / ((full[k1][s] + full[k2][s]) / 2))
    worst = max(full[k1], key=lambda s: abs(full[k1][s] - full[k2][s])
                / ((full[k1][s] + full[k2][s]) / 2))
    print(f"  批间相对差最小：**{best}**（"
          f"{abs(full[k1][best]-full[k2][best])/((full[k1][best]+full[k2][best])/2)*100:.1f}%）")
    print(f"  批间相对差最大：**{worst}**（"
          f"{abs(full[k1][worst]-full[k2][worst])/((full[k1][worst]+full[k2][worst])/2)*100:.1f}%）")
    print()
    print("  **读法**：批间差若明显小于现行 P95 的差，说明**环境差异为主**——")
    print("  加样本量没用，只能多次测量取中位数；")
    print("  若批内差与批间差同量级，说明**估计量噪声也占一份**，加样本量有用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())