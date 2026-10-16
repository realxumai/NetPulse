"""20 轮（8 列，含 `ifLastChange`）算 `Load`，并与 A4′ 的 20 轮（7 列）对比。

## ⚠ 这是**跨批次**比较，方法上有局限，必须说清

| | A4′（10-15 16:41~17:53） | 本轮（10-16 15:51~16:37） |
|---|---|---|
| 轮数 | 20 | 20 |
| 超时/重试 | `8/1` | `8/1` |
| 并发 | 3 | 3 |
| **列** | **7（无 `ifLastChange`）** | **8** |
| 墙钟 | 72.3 分钟 | **46.3 分钟** |

⚠ **同一批设备、同样参数，墙钟差 36%** —— 而口径只差一列（约 0.3 秒/轮，全轮约 3%）。
**这个差远大于口径差异，说明批次间波动本身就很大。**

3 轮那次的同批次对照量过：未改动列的 `|Δ%|` **中位 2.5% / 最大 9.4%**。
本轮用那个尺子来判「加列是否显著」。

## 三条输出分开给

1. **可以直接用的**：本轮自身的 `Load`（20 样本，口径自证在产物里）
2. **需要打折扣的**：与 A4′ 的差值——**因为跨批次**
3. **不能做的**：把这个差值直接当成「加列的代价」

## 参照

A4′：`Load(P=60) = 19.020`、`ΣT_p95 = 1141.2s`、单轮 P95 中位 **4.27s**、范围 1.40–55.67、
>30 秒的台 **20**、满轮占比 54.2%、作废轮 25。
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
A_CLASS = HERE.parent / "2026-10-14-a-class-test-plan"
CUR = json.loads((A_CLASS / "a4_fleet_p95_lcb20.json").read_text(encoding="utf-8"))
A4P = json.loads((A_CLASS / "a4_fleet_p95_t8r1.json").read_text(encoding="utf-8"))

PERIOD = 60.0
LC = "接口变化 ifLastChange"
OPER = "接口状态 ifOperStatus"


def line(c: str = "=") -> None:
    print(c * 80)


def collect(d: dict) -> tuple[dict, list]:
    by_id = {s["id"]: s for s in d["switches"]}
    rows = []
    for sid, s in by_id.items():
        p = s.get("p95")
        if isinstance(p, (int, float)):
            rows.append((sid, float(p), s.get("valid", 0)))
    return by_id, sorted(rows)


def main() -> int:
    line()
    print("① 口径自证（写在产物里的，不靠文件名）")
    line()
    for name, d in (("A4′ 10-15", A4P), ("本轮 10-16", CUR)):
        print(f"  {name}: repeats={d['repeats']} concurrency={d['concurrency']} "
              f"timeout={d['snmp_timeout']} retries={d['snmp_retries']} "
              f"method={d['method']} wall={d['wall_seconds']}s "
              f"ifLastChange={d.get('with_if_last_change', False)}")
    assert A4P["repeats"] == CUR["repeats"] == 20
    assert A4P["concurrency"] == CUR["concurrency"] == 3
    assert A4P["snmp_timeout"] == CUR["snmp_timeout"]
    assert A4P.get("with_if_last_change", False) is False
    assert CUR.get("with_if_last_change") is True

    cur_by, cur_rows = collect(CUR)
    a4_by, a4_rows = collect(A4P)

    line()
    print("② 本轮自身的 Load（20 样本，口径含 ifLastChange）")
    line()
    cur_sigma = sum(r[1] for r in cur_rows)
    a4_sigma = sum(r[1] for r in a4_rows)
    both = sorted(set(cur_by) & set(a4_by))
    common_cur = [cur_by[i]["p95"] for i in both if isinstance(cur_by[i].get("p95"), (int, float))]
    common_a4 = [a4_by[i]["p95"] for i in both if isinstance(a4_by[i].get("p95"), (int, float))]
    print(f"  台数 {len(cur_rows)}（可算 P95）")
    print(f"  ΣT_p95 = {cur_sigma:8.2f}s  →  **Load(P={PERIOD:.0f}) = {cur_sigma / PERIOD:.3f}**")
    print(f"  单轮 P95：中位 {statistics.median([r[1] for r in cur_rows]):.3f}  "
          f"min {min(r[1] for r in cur_rows):.3f}  "
          f"max {max(r[1] for r in cur_rows):.3f}")
    over30 = [r for r in cur_rows if r[1] > 30]
    print(f"  >30 秒的台：{len(over30)}  {[r[0] for r in over30]}")
    full = sum(1 for r in cur_rows if r[2] == 20)
    print(f"  满轮 20/20：{full} / {len(cur_rows)} = "
          f"{full / len(cur_rows) * 100:.1f}%")
    rej = sum(len(s.get("rejected", [])) for s in CUR["switches"])
    print(f"  作废轮次：{rej}")

    line()
    print("③ 与 A4′（20 轮、7 列）对比 —— ⚠ **跨批次**")
    line()
    print(f"  A4′  ΣT_p95 = {a4_sigma:8.2f}s  →  Load = {a4_sigma / PERIOD:.3f}   （墙钟 {A4P['wall_seconds']}s）")
    print(f"  本轮 ΣT_p95 = {cur_sigma:8.2f}s  →  Load = {cur_sigma / PERIOD:.3f}   （墙钟 {CUR['wall_seconds']}s）")
    print(f"  差 {(cur_sigma - a4_sigma):+.2f}s（{(cur_sigma / a4_sigma - 1) * 100:+.2f}%）"
          f" → Load {(cur_sigma - a4_sigma) / PERIOD:+.3f}")

    # 只在公共台上比
    ids = sorted(set(cur_by) & set(a4_by))
    pair = [(i, float(a4_by[i]["p95"]), float(cur_by[i]["p95"])) for i in ids
            if isinstance(a4_by[i].get("p95"), (int, float))
            and isinstance(cur_by[i].get("p95"), (int, float))]
    pcts = [(c - a) / a * 100 for _, a, c in pair if a]
    print()
    print(f"  逐台对比（{len(pair)} 台）：Δ% 中位 {statistics.median(pcts):+.2f}%  "
          f"区间 {min(pcts):+.1f}% … {max(pcts):+.1f}%")

    line()
    print("④ ★ 批次间波动的尺子（3 轮同批次对照测出来的）")
    line()
    print("  未改动列在同一批次里的 |Δ%| ：中位 2.5% / 最大 9.4%")
    print("  A4′ 墙钟 72.3 分钟 vs 本轮 46.3 分钟 —— **同参数同设备差 36%**")
    print(f"  本轮与 A4′ 的逐台 Δ% 中位 {statistics.median(pcts):+.2f}%")
    print()
    delta_pct = (cur_sigma / a4_sigma - 1) * 100
    if abs(delta_pct) <= 10:
        print(f"  判定：**差 {delta_pct:+.1f}% 落在波动量级内** →")
        print("        **不能断定是加列造成的**；但也没有证据说加列没影响。")
        print("        可说的是：**Load 的量级没变，仍在 20 附近，`W_rec=28` 那一档不变**。")
    else:
        print(f"  判定：差 {delta_pct:+.1f}% 超出波动量级 → 需要同批次复跑才能归因。")

    line()
    print("⑤ 本轮新增列本身")
    line()
    med = CUR["column_seconds_fleet_median"]
    print(f"  `{LC}` 全网逐台中位 {med.get(LC)} 秒")
    print(f"  对照 `{OPER}` {med.get(OPER)} 秒")
    lc_rows = [s["column_rows"][LC] for s in CUR["switches"] if LC in s.get("column_rows", {})]
    op_rows = [s["column_rows"][OPER] for s in CUR["switches"] if OPER in s.get("column_rows", {})]
    print(f"  覆盖 {len(lc_rows)}/{len(CUR['switches'])} 台，0 行的 {sum(1 for n in lc_rows if not n)} 台")
    same = sum(1 for a, b in zip(sorted(zip([s['id'] for s in CUR['switches'] if LC in s.get('column_rows', {})], lc_rows)),
                                   sorted(zip([s['id'] for s in CUR['switches'] if OPER in s.get('column_rows', {})], op_rows)))
               if a == b)
    print(f"  逐台行数与 ifOperStatus 相同：{same}/{len(lc_rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())