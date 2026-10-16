"""7 列 vs 8 列（同批次）逐台对拍：加 `ifLastChange` 到底让 `T_snmp` 变多少。

## 为什么必须同批次

10-15 的 A4′（7 列）与今天这两份若跨日期比较，**网络条件、设备负载、
时间段的差异全都会混进来**。而这次要回答的问题很小——**多读一列要多少秒**——
所以两份必须是同一批次、同参数（`8/1`）、同一并发（3）、同样 3 轮。

## 逐台对拍，不是只比总量

只比「全网中位数」会把个别慢台的变化平均掉，而 `Load` 用的是**每台 P95 之和**。

## ★ 本脚本自带一把尺子：未改动列的批次间波动

口径没动的列在两份之间**仍然会有差**，那就是纯网络/负载波动。
**把 ② 的 Δ% 与这把尺子比**：若同量级，就分不出「加列的代价」与「这轮的波动」，
3 轮样本不成立。这条比「Δ% 有多大」本身更能说明问题。

## ⚠ 这份产物是 3 轮，`Load` 不能直接拿来替换 A4′ 的 19.020

n=3 时「P95」实际取到的是**样本里的最大值**，与 n=20 的第 95 百分位
**不是同一个统计量**——本仓库已经因为「n=3 不是 P95」批过一次（V7 §15.1）。
所以本脚本把两件事分开报：可直接用的（覆盖、耗时、作废）与必须跑满 20 轮的（`Load`）。

## 两次踩到的探针错，方法写在这里免得再犯

1. **字段名按产物实际结构读**：列数据在 `column_seconds` / `column_rows`。
   第一版写成 `columns`，读不到 → 报成「采到该列的台数 0」。
   **「按想象中的结构去找，找不到就当成没有」**——AGENTS.md 记的 E2 错因就是这个。
2. **逐台比较必须按 id 对齐**，不能 `zip` 两个各自已排序的列表：
   那是按 ifIndex 排序，不是按设备对齐，配出来的「相同」毫无意义。
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
A_CLASS = HERE.parent / "2026-10-14-a-class-test-plan"
BASE = json.loads((A_CLASS / "a4_fleet_p95_lcb0.json").read_text(encoding="utf-8"))
WITH = json.loads((A_CLASS / "a4_fleet_p95_lcb1.json").read_text(encoding="utf-8"))

PERIOD = 60.0
LC = "接口变化 ifLastChange"
OPER = "接口状态 ifOperStatus"


def quantile(xs: list[float], frac: float) -> float:
    s = sorted(xs)
    if not s:
        return float("nan")
    return s[min(len(s) - 1, max(0, int(round(frac * (len(s) - 1)))))]


def line(char: str = "=") -> None:
    print(char * 80)


def main() -> int:
    line()
    print("口径自证（写在产物里的，不靠文件名）")
    line()
    for name, d in (("7 列基线 _lcb0", BASE), ("8 列 _lcb1", WITH)):
        print(f"  {name}: with_if_last_change={d.get('with_if_last_change')}  "
              f"repeats={d.get('repeats')}  concurrency={d.get('concurrency')}  "
              f"timeout={d.get('snmp_timeout')}  retries={d.get('snmp_retries')}")
    assert BASE.get("with_if_last_change") is False
    assert WITH.get("with_if_last_change") is True
    assert BASE["repeats"] == WITH["repeats"]
    assert BASE["snmp_timeout"] == WITH["snmp_timeout"]
    assert BASE["concurrency"] == WITH["concurrency"]

    # ---------------------------------------------------------- ① 新增列
    print()
    line()
    print("① 新增列本身：覆盖与耗时（**这部分结论可以直接用**）")
    line()
    lc_by_id: dict[int, object] = {}
    op_by_id: dict[int, object] = {}
    secs_lc: list[float] = []
    secs_op: list[float] = []
    for s in WITH["switches"]:
        rows = s.get("column_rows", {})
        secs = s.get("column_seconds", {})
        if LC in rows:
            lc_by_id[s["id"]] = rows[LC]
            secs_lc += list(secs.get(LC, []))
        if OPER in rows:
            op_by_id[s["id"]] = rows[OPER]
            secs_op += list(secs.get(OPER, []))

    total = len(WITH["switches"])
    print(f"  采到 `{LC}` 的台数：{len(lc_by_id)} / {total}")
    zero = [i for i, n in lc_by_id.items() if not n]
    print(f"    行数为 0 的台：{len(zero)} {sorted(zero)[:8]}")

    lc_n = list(lc_by_id.values())
    op_n = list(op_by_id.values())
    print(f"  行数分布：中位 {statistics.median(lc_n)}  "
          f"区间 {min(lc_n)} … {max(lc_n)}")
    print(f"  参照 `{OPER}`：中位 {statistics.median(op_n)}  "
          f"区间 {min(op_n)} … {max(op_n)}")

    # ★ 按 id 对齐
    both = sorted(set(lc_by_id) & set(op_by_id))
    same = [i for i in both if lc_by_id[i] == op_by_id[i]]
    diff = [(i, lc_by_id[i], op_by_id[i]) for i in both if lc_by_id[i] != op_by_id[i]]
    print(f"    ★ 逐台行数与 ifOperStatus 相同：{len(same)} / {len(both)}"
          f"（同表同索引空间，**应当全部相同**）")
    if diff:
        print(f"    ★ 不一致（要逐台查）：{diff[:8]}")

    print()
    print(f"  `{LC}` 逐轮秒数 n={len(secs_lc)}")
    print(f"    中位 {statistics.median(secs_lc):.3f}  "
          f"P95 {quantile(secs_lc, 0.95):.3f}  最大 {max(secs_lc):.3f}")
    print(f"  `{OPER}` 逐轮秒数 n={len(secs_op)}（对照组，同一张表）")
    print(f"    中位 {statistics.median(secs_op):.3f}  "
          f"P95 {quantile(secs_op, 0.95):.3f}  最大 {max(secs_op):.3f}")
    print("    ★ 两者应当同量级——`ifLastChange` 与 `ifOperStatus` "
          "在同一张表同一索引空间（ifEntry 第 8、9 列）")

    # ---------------------------------------------------------- ② 逐台 P95
    print()
    line()
    print("② 逐台 P95 对比（**n=3，与 A4′ 的 n=20 不是同一统计量**）")
    line()
    base_by_id = {s["id"]: s for s in BASE["switches"]}
    with_by_id = {s["id"]: s for s in WITH["switches"]}
    rows = []
    for sid in sorted(set(base_by_id) & set(with_by_id)):
        pb = base_by_id[sid].get("p95")
        pw = with_by_id[sid].get("p95")
        if isinstance(pb, (int, float)) and isinstance(pw, (int, float)) and pb:
            rows.append((sid, pb, pw, pw - pb, (pw - pb) / pb * 100))
    deltas = [r[3] for r in rows]
    pcts = [r[4] for r in rows]
    print(f"  可比台数 {len(rows)}")
    print(f"  Δ P95 中位 {statistics.median(deltas):+.3f}s  "
          f"区间 {min(deltas):+.3f} … {max(deltas):+.3f}s")
    print(f"  Δ%   中位 {statistics.median(pcts):+.2f}%  "
          f"区间 {min(pcts):+.2f}% … {max(pcts):+.2f}%")
    worse = sorted((r for r in rows if r[3] > 0), key=lambda x: -x[3])
    print(f"  变慢 {len(worse)} / {len(rows)} 台，变快 {len(rows) - len(worse)} 台")
    for r in worse[:5]:
        print(f"    id={r[0]:<6} {r[1]:7.3f}s -> {r[2]:7.3f}s  ({r[4]:+.1f}%)")

    # ---------------------------------------------------------- ③ 尺子
    print()
    line()
    print("③ ★ 未改动列的批次间波动 —— 判定 ② 是否可信的尺子")
    line()
    print("  口径没动却仍变化的列 = 纯网络/负载波动。")
    print("  ★ 若 ② 的 Δ% 落在同一量级，就分不出「加列的代价」与「这轮的波动」。")
    fluct = []
    for label in BASE["column_seconds_fleet_median"]:
        if label == LC or label not in WITH["column_seconds_fleet_median"]:
            continue
        mb = BASE["column_seconds_fleet_median"][label]
        mw = WITH["column_seconds_fleet_median"][label]
        if mb:
            pct = (mw / mb - 1) * 100
            fluct.append(abs(pct))
            print(f"    {label:<22} {mb:7.3f}s -> {mw:7.3f}s  ({pct:+6.1f}%)")
    med_f = statistics.median(fluct)
    med_d = abs(statistics.median(pcts))
    print()
    print(f"  未改动列的 |Δ%| ：中位 {med_f:.1f}%  最大 {max(fluct):.1f}%")
    print(f"  ② 的 Δ% 中位     ：{med_d:.1f}%")
    verdict = ("★ 同量级 —— **3 轮分不出**，要跑满 20 轮才成立"
               if med_d <= max(fluct) else "大于波动上界，3 轮已可分辨")
    print(f"  判定：{verdict}")

    # ---------------------------------------------------------- ④ 作废
    print()
    line()
    print("④ 作废情况（加列会不会让「读不完就作废」的台变多）")
    line()
    for name, d in (("7 列", BASE), ("8 列", WITH)):
        fl = d["fleet"]
        print(f"  {name}: 有有效样本 {fl['with_valid_samples']}/{fl['total']}  "
              f"零有效 {fl['zero_valid']}")
    new_zero = sorted(set(WITH["fleet"]["zero_valid"]) - set(BASE["fleet"]["zero_valid"]))
    print(f"  加列后新增零有效的台：{new_zero or '无'}")
    print(f"  rejected 轮次 7 列 {sum(len(s.get('rejected', [])) for s in BASE['switches'])}"
          f"  / 8 列 {sum(len(s.get('rejected', [])) for s in WITH['switches'])}")

    # ---------------------------------------------------------- ⑤ Load
    print()
    line()
    print(f"⑤ Load(P={PERIOD:.0f}) 复算 —— ⚠ **n=3，不能替换 A4′ 的 19.020**")
    line()
    sb = sum(r[1] for r in rows)
    sw = sum(r[2] for r in rows)
    print(f"  ΣT_p95  7 列 = {sb:8.2f}s  →  Load = {sb / PERIOD:6.3f}")
    print(f"  ΣT_p95  8 列 = {sw:8.2f}s  →  Load = {sw / PERIOD:6.3f}")
    print(f"  增量 {sw - sb:+.2f}s（{(sw / sb - 1) * 100:+.2f}%）→ Load {((sw - sb) / PERIOD):+.3f}")
    print()
    print("  ⚠ 与 A4′（n=20，19.020）**不可比**：n=3 时 P95 取到的是样本最大值，")
    print("     n=20 取第 95 百分位，两者不是同一个统计量。")
    print("     要更新 §2.5 必须跑满 20 轮（约 77 分钟，与 A4′ 同口径同参数）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())