"""P0-1：把 §15.2-2 的 77 台调度结论外推到 §十四 规划的 200 台 / 5000 端口。

**不连设备、不写库。** 输入只有两类：
① 达梦 `task_runs.message` 里的 `per_switch_sec`（逐台 `T_round,i = mac + side`）与 `duration_sec`（整轮墙钟）；
② `test/2026-10-22-w5-2-capacity/w_sweep_result.txt` 里**已知的 W 值**（550/551→19、552/553→13、554/555→8）。

## 为什么要做

W2-5 证明了 77 台在 `W=19`、`memory` 锁下墙钟 65–69 秒，`P=90` 有余量。
但 §十四 的容量规划是 **200 台 / 5000 端口**（2.6 倍）。**77 台的结论不能当 200 台的承诺**——
那与「不得按 FDB 行数外推采集耗时」是同一类错。本脚本给的是**区间**，不是假精确的单值。

## 口径纪律（每条都有出处，违反就整个作废）

| 规则 | 出处 |
|---|---|
| `T_round,i` 只取 `per_switch_sec`（mac + side），**不用 `duration_sec / 台数`** | §2.1、`capacity_calc.py` 同款警告 |
| **`memory` 锁与 `redis` 锁的轮次不并批** | W2-5 NOTES「混口径的数不能互算」 |
| `P95` 用 nearest-rank，与中位数分两列 | §2.5.3、AGENTS「统计量与判据不可互串」 |
| 模型必须先复现 77 台实测才许外推 | 本计划 §三 P0-1 第一道闸 |
| **`capacity.schedule_gap()` 不含每轮固定开销**，加 fixed 项是本脚本补的，不改动仓库函数 | W2-5 事实 3（14.6–18.8 秒） |

## 两个模型，不假装精确

采集段墙钟怎么随台数涨，取决于「并发压慢」有多强。数据里只有 77 台一个规模，
所以**无法定标度**，只能给出两个方向的界：

- **模型 B（乐观界）**：把 W=8 时的逐台耗时当净耗时，`ΣT / W + fixed`。
  **它假设「加 W 能降每台耗时」，而 W2-5 事实 1 已实测证伪**（W=8 与 W=19 墙钟相同）。
  所以这一列**只能当乐观值读，不能当承诺**。
- **模型 A（保守界）**：W2-5 实测 `ΣT / W ≈ 48.4~54.0` **不随 W 变**（ΣT ∝ W），
  即采集段墙钟由「台数 × 单台争抢当量」决定、**加 W 不救**。
  按此把 `C = ΣT/W` 正比外推到 200 台。
  **它的假设是 `C ∝ N`，而这需要第二个规模才能验——77 台是唯一样本。**

**真实值落在 [B, A] 之间，而这个区间宽到判不了 `P=90` 够不够——这个「判不了」就是本项的结论**，
比硬给一个数诚实。收窄要实测，路径见脚本第 6 节。
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import text  # noqa: E402

import netpulse.dm_dialect  # noqa: F401,E402
from netpulse.capacity import schedule_gap, within_period  # noqa: E402
from netpulse.db import make_engine  # noqa: E402

# w_sweep_result.txt 里 W 已知的轮次（10-22 17:20，memory 锁）。
W_KNOWN = {550: 19, 551: 19, 552: 13, 553: 13, 554: 8, 555: 8}
# W2-5 的 20 轮连续窗口（run 530–549），当时副本数 = 19。
W25_WINDOW = range(530, 550)
W25_WINDOW_W = 19

PLAN_N = 200          # §十四 规划台数
CURRENT_N = 77
PERIODS = (60, 90, 120, 180)
WORKERS = (8, 13, 19, 28, 38)
REPROD_TOL = 0.10     # 复现判据：±10%
SEED = 20261028


def nearest_rank_p95(values):
    """§2.5.3：n 个样本取第 ceil(0.95n) 个。**与中位数不是一回事。**"""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return ordered[rank - 1]


def median(values):
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def t_round(entry):
    """§2.1：一台在一个周期里占用工人的秒数 = `mac + side`。

    `per_switch_sec` 的值实测是 `{"mac": 3.902, "side": 6.107}`，**不是标量**。
    `side` 在该轮没采旁路列时可能为 None 或缺失——按 0 计（降频档位下本来就不采）。
    """
    return float(entry["mac"]) + float(entry.get("side") or 0.0)


def load_runs():
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    out = []
    with engine.connect() as conn:
        rows = conn.execute(text(
            "select id, started_at, message from task_runs order by id")).fetchall()
    for rid, started, msg in rows:
        try:
            d = json.loads(msg or "{}")
        except Exception:
            continue
        per = d.get("per_switch_sec") or {}
        dur = d.get("duration_sec")
        if not per or dur is None:
            continue
        out.append({"id": rid, "started": str(started), "lock": d.get("lock_mode"),
                    "dur": float(dur),
                    "per": {int(k): t_round(v) for k, v in per.items()},
                    "side_round_no": d.get("side_round_no")})
    return out


def summarize(rounds, label, w_hint=None):
    """一批轮次的调度画像。w_hint 为 None 时只报 ΣT 与墙钟，不反推 W。"""
    t_sums = [sum(r["per"].values()) for r in rounds]
    wall = [r["dur"] for r in rounds]
    # 逐台 P95（nearest-rank，跨该批各轮）
    ids = sorted({i for r in rounds for i in r["per"]})
    p95 = {i: nearest_rank_p95([r["per"][i] for r in rounds if i in r["per"]]) for i in ids}
    p95_vals = [v for v in p95.values() if v is not None]
    return {
        "label": label,
        "rounds": len(rounds),
        "switches": len(ids),
        "lock_modes": sorted({r["lock"] for r in rounds if r["lock"]}),
        "wall_median": round(median(wall), 2),
        "wall_min": round(min(wall), 2),
        "wall_max": round(max(wall), 2),
        "sigma_T_median": round(median(t_sums), 1),
        "per_switch_p95_sum": round(sum(p95_vals), 1),
        "per_switch_p95_median": round(median(p95_vals), 2),
        "per_switch_p95_max": round(max(p95_vals), 2),
        "W_used": w_hint,
        "sigmaT_over_W": (round(median(t_sums) / w_hint, 2) if w_hint else None),
        "fixed_overhead": (round(median(wall) - median(t_sums) / w_hint, 2) if w_hint else None),
        "per_switch_median": round(median([v for r in rounds for v in r["per"].values()]), 2),
    }


def main():
    runs = load_runs()
    by_id = {r["id"]: r for r in runs}

    # ---------- 1) 标定：W 已知的 memory 锁轮次 ----------
    calib = []
    for rid, w in sorted(W_KNOWN.items()):
        r = by_id.get(rid)
        if not r or r["lock"] != "memory":
            continue
        sigma_t = sum(r["per"].values())
        gap = schedule_gap(list(r["per"].values()), w)      # 仓库函数：S = ΣT / W
        calib.append({"run": rid, "W": w, "wall": round(r["dur"], 2),
                      "sigma_T": round(sigma_t, 1), "S_model": round(gap, 2),
                      "fixed": round(r["dur"] - gap, 2),
                      "p95_of_round": round(nearest_rank_p95(list(r["per"].values())), 2)})
    fixed_vals = [c["fixed"] for c in calib]
    c_vals = [c["S_model"] for c in calib]

    print("=== 1) 模型标定（W 已知的 6 轮，memory 锁）===")
    for c in calib:
        print(f"  run {c['run']:>3} W={c['W']:>2}  墙钟 {c['wall']:>6.2f}s  "
              f"ΣT {c['sigma_T']:>6.1f}s  S=ΣT/W {c['S_model']:>5.2f}s  "
              f"fixed {c['fixed']:>5.2f}s")
    fixed_med = median(fixed_vals)
    c_at_19 = median([c["S_model"] for c in calib if c["W"] == 19])
    print(f"  fixed 中位 = {fixed_med:.2f}s  范围 {min(fixed_vals):.2f}–{max(fixed_vals):.2f}s"
          f"   （W2-5 记 14.6–18.8s）")
    print(f"  C = ΣT/W @W=19 中位 = {c_at_19:.2f}s")

    # ---------- 2) 复现闸：用 W=19 的 20 轮窗口自洽 ----------
    w25 = [by_id[i] for i in W25_WINDOW if i in by_id and by_id[i]["lock"] == "memory"]
    s25 = summarize(w25, "W2-5 的 20 轮（W=19, memory）", W25_WINDOW_W)
    model_wall = s25["sigmaT_over_W"] + fixed_med if s25["sigmaT_over_W"] else None
    err = (abs(model_wall - s25["wall_median"]) / s25["wall_median"]) if model_wall else None
    print("\n=== 2) 复现闸（必须先过，才许外推）===")
    print(f"  样本：{s25['rounds']} 轮 / {s25['switches']} 台  墙钟中位 {s25['wall_median']}s "
          f"（{s25['wall_min']}–{s25['wall_max']}）")
    print(f"  模型墙钟 = ΣT/W + fixed = {s25['sigmaT_over_W']} + {fixed_med:.2f} "
          f"= {model_wall:.2f}s")
    print(f"  误差 {err:.1%}  →  {'通过' if err <= REPROD_TOL else '不通过：禁止外推'}")
    if err > REPROD_TOL:
        print("  ★ 模型不成立，P0-1 到此为止。先修模型，不交『看着合理』的数。")
        return 1

    # ---------- 3) 口径对照：memory vs redis（不并批，只并排）----------
    mem_all = [r for r in runs if r["lock"] == "memory"]
    redis_all = [r for r in runs if r["lock"] == "redis"]
    # 这两批内部 W 不统一（554/555 是 W=8），所以**不传 w_hint**，只报 ΣT 与墙钟。
    s_mem = summarize(mem_all, "全部 memory 锁轮次")
    s_redis = summarize(redis_all, "全部 redis 锁轮次")
    print("\n=== 3) 锁口径对照（★ 只并排，绝不互算）===")
    for s in (s_mem, s_redis):
        print(f"  {s['label']}: {s['rounds']} 轮  墙钟中位 {s['wall_median']}s "
              f"({s['wall_min']}–{s['wall_max']})  ΣT中位 {s['sigma_T_median']}s  "
              f"逐台中位 {s['per_switch_median']}s  逐台P95中位 {s['per_switch_p95_median']}s")
    print("  ⚠ 两批的墙钟差 **不能直接归因于锁**：时段、设备状态、网络都不同"
          "（10-26 08:31 的 redis 轮次只要 63–64 秒，与 memory 批接近）。")
    print("  ⚠ 锁开销要单独量 → 属 P0-2。")

    # ---------- 4) 外推：两个模型给区间 ----------
    # C 有两个来源，**都保留，不取平均**：
    #   C_window —— W2-5 的 20 轮窗口（n=20，样本多，但当时环境比标定轮快）
    #   C_calib  —— 550/551 两轮标定值（与 fixed 同批，口径最自洽，但 n=2）
    sigma_C_window = s25["sigmaT_over_W"]
    sigma_C_calib = median([c["S_model"] for c in calib if c["W"] == 19])
    sigma_at_8 = median([c["S_model"] for c in calib if c["W"] == 8])

    print("\n=== 4) 外推到 200 台 ===")
    print(f"  77 台 @W=19 的采集段 C：窗口口径 {sigma_C_window:.2f}s / 标定口径 {sigma_C_calib:.2f}s"
          f"（差 {abs(sigma_C_calib - sigma_C_window) / sigma_C_window:.1%}，两个都用，不平均）")
    print(f"  fixed = {fixed_med:.2f}s")
    print("  ★ 模型 B 不是「下界」：它拿 W=8 时的逐台值当净耗时，再除以更大的 W——")
    print("    而 W=8 的逐台值本身已含 W=8 的争抢，且 W2-5 事实 1 实测「W=8 与 W=19 墙钟相同」，")
    print("    **已经证伪了『加 W 能降每台耗时』**。所以 B 只能当**乐观界**读。")

    # 逐台样本：light = W=8 两轮（争抢相对最轻），heavy = W=19 两轮（生产口径）
    light = [by_id[i] for i in (554, 555) if i in by_id]
    heavy = [by_id[i] for i in (550, 551) if i in by_id]
    light_samples = [v for r in light for v in r["per"].values()]
    heavy_samples = [v for r in heavy for v in r["per"].values()]

    import random
    rng = random.Random(SEED)

    def boot(samples, n):
        return [rng.choice(samples) for _ in range(n)]

    results = []
    for W in WORKERS:
        for P in PERIODS:
            # 模型 B（乐观）：W=8 的逐台样本 Bootstrap 到 200 台，ΣT/W + fixed
            b_T = boot(light_samples, PLAN_N)
            b_wall = schedule_gap(b_T, W) + fixed_med
            # 模型 A（保守）：C 正比台数、与 W 无关（W2-5 事实 2 的不变量外推），+ fixed
            scale = PLAN_N / CURRENT_N
            a_wall_lo = sigma_C_window * scale + fixed_med
            a_wall_hi = sigma_C_calib * scale + fixed_med
            results.append({
                "W": W, "P": P,
                "B_wall": round(b_wall, 1), "B_ok": within_period(b_T, P - fixed_med, W),
                "A_wall_lo": round(a_wall_lo, 1), "A_wall_hi": round(a_wall_hi, 1),
                "A_ok": a_wall_hi <= P,
            })
    print(f"\n  {'W':>3} {'P':>4} | {'B(乐观)':>8} {'B≤P':>5} | {'A(保守)区间':>16} {'A≤P':>5}")
    for r in results:
        print(f"  {r['W']:>3} {r['P']:>4} | {r['B_wall']:>8.1f} {str(r['B_ok']):>5} | "
              f"{r['A_wall_lo']:>7.1f}–{r['A_wall_hi']:<7.1f} {str(r['A_ok']):>5}")

    # ---------- 5) 最坏情形：把当下最慢的 5 台重复 3 份塞进 200 台 ----------
    slow5 = sorted(heavy_samples, reverse=True)[:5]
    worst = [rng.choice(heavy_samples) for _ in range(PLAN_N - 15)] + slow5 * 3
    print("\n=== 5) 最坏情形对照（Bootstrap 会削平尾部，所以单独塞最慢台）===")
    for W in (19, 38):
        print(f"  最慢 5 台各塞 3 份 @W={W}：乐观口径墙钟 {schedule_gap(worst, W) + fixed_med:.1f}s")

    # ---------- 6) 判定 ----------
    print("\n=== 6) 判定（P=90 / 200 台）===")
    b_at = {r["W"]: r for r in results if r["P"] == 90}
    a90 = [r for r in results if r["P"] == 90][0]
    print(f"  乐观口径 @W=19：{b_at[19]['B_wall']}s → {'撑得住' if b_at[19]['B_ok'] else '撑不住'}")
    print(f"  乐观口径 @W=38：{b_at[38]['B_wall']}s → {'撑得住' if b_at[38]['B_ok'] else '撑不住'}")
    print(f"  保守口径：{a90['A_wall_lo']}–{a90['A_wall_hi']}s（与 W 无关）→ 撑不住 P=90")
    print("  ★ **结论不是『P=90 够用』也不是『不够用』，而是：现有数据判不了。**")
    print("    两个口径的差全在『争抢是否随台数线性涨』这一条假设上，")
    print("    而它需要**第二个规模**才能定标——77 台是唯一样本，无法验标度。")
    print("  收窄路径（按代价排序）：")
    print("    ① 放量到 120–150 台时**同一窗口跑 20 轮**，直接测 C 的标度（最便宜，随放量自然发生）；")
    print("    ② 拆事务（W2-3）——**上面那句『它只值 16.5 秒』已由 P0-2 更正**："
          "16.5 秒里只有一小半是事务，大头是派发负载不均，见第 7 节；")
    print("    ③ 继续降频（§4.3.9 已把 Σside 压掉 78–81%）——**这是唯一能动采集段的杠杆**；")
    print("    ④ 直接把 `P` 提到 150–180 秒换确定性（§2.5.2 的『宁保守不冒进』）。")

    # ---------- 7) fixed 的构成（P0-2 的产出，**不改上面的网格，只加敏感性**） ----------
    # W2-5 把 `墙钟 − ΣT/W` 整份记成「结算、落库、事务提交与 barrier 等待」，
    # 并据此得出「要压到 P=60 得先拆事务」。
    # P0-2 的 `lock_tail.py` 推翻了这份归因的**大头**：同一批轮次上做纯计算派发模拟，
    # `墙钟 − ΣT/W = 负载不均 + 真固定开销`，而负载不均是 list scheduling 的尾巴
    # （**没有任何 DB、没有任何 Redis**：重放里只有一个 sleep 和本地锁）。
    # 模拟器可信度：mac 段预测 31.50s vs 重放实测 32.78s（+4%）。
    lt_path = Path(__file__).with_name("lock_tail_result.json")
    split = None
    if lt_path.exists():
        lt = json.loads(lt_path.read_text(encoding="utf-8"))
        e5 = {s["step"]: s for s in lt["steps"] if s["step"].startswith("E5_dispatch")}
        split = {k.split("_")[-1]: v for k, v in e5.items()}
    print("\n=== 7) fixed 的构成（P0-2 交叉引用）===")
    if split and "memory" in split:
        m = split["memory"]
        tail, true_fixed = m["median_imbalance_sec"], m["median_residual_after_imbalance_sec"]
        lpt = m["median_LPT_saves_sec"]
        print(f"  memory 批 {m['rounds_n']} 轮：不均中位 **{tail}s** + 真固定开销中位 **{true_fixed}s**"
              f" = {round(tail + true_fixed, 2)}s（对上 W2-5 的 14.6~18.8s 区间）")
        print(f"  ★ **拆事务只值 {true_fixed}s，改派发顺序（LPT，长的先派）值 {lpt}s。**")
        print(f"  77 台 @W=19：{s25['wall_median']}s − {lpt}s ≈ **{round(s25['wall_median'] - lpt, 1)}s**"
              f" → {'< 60 秒，P=60 重新变成候选' if s25['wall_median'] - lpt < 60 else '仍 > 60 秒'}")
        print("  ⚠ 但**W2-5 的『W 已经不是瓶颈』仍然成立**：LPT 改的是**同一 W 内的派发顺序**，")
        print("    不是加 W。两者是不同的动作，别混。")
        print("  ⚠ 这是纯计算 + 单段重放验证，**真机一轮 A/B 未做**，属 P0 收尾后的第一个复测项。")
        alt = {
            "source": "lock_tail.py E5_dispatch_memory",
            "imbalance_sec": tail, "true_fixed_sec": true_fixed,
            "LPT_saves_sec": lpt,
            "simulator_check": {"predicted_mac_makespan": 31.5,
                                "replayed_mac_wall": 32.78, "error": "+4%"},
            "wall_77_at_W19_after_LPT": round(s25["wall_median"] - lpt, 1),
            "grid_200_with_true_fixed": [
                {"W": W, "B_wall_minus_13": round(r_["B_wall"] - (fixed_med - true_fixed), 1)}
                for W in WORKERS for r_ in [next(x for x in results
                                                 if x["W"] == W and x["P"] == 90)]],
            "note": "把 fixed 从 16.5s 换成 3.36s 后，200 台乐观口径整体下移约 13 秒；"
                    "保守口径（C ∝ N）同样下移 13 秒，但**它仍由标度假设卡着，不是由 fixed 卡着**。",
        }
    else:
        alt = None
        print("  未找到 lock_tail_result.json（P0-2 还没跑）→ 本节跳过。")

    out = Path(__file__).resolve().parent / "scale_extrapolate_result.json"
    out.write_text(json.dumps({
        "seed": SEED, "plan_n": PLAN_N, "current_n": CURRENT_N,
        "reproduction": {"wall_median_77": s25["wall_median"], "model_wall": round(model_wall, 2),
                         "error": round(err, 4), "passed": err <= REPROD_TOL},
        "fixed_overhead_sec": {"median": round(fixed_med, 2),
                               "range": [round(min(fixed_vals), 2), round(max(fixed_vals), 2)]},
        "C_at_W19": {"window_n20": round(sigma_C_window, 2), "calib_n2": round(sigma_C_calib, 2)},
        "C_at_W8": round(sigma_at_8, 2),
        "calibration": calib,
        "w25_20rounds": s25, "memory_batch": s_mem, "redis_batch": s_redis,
        "samples": {"light_W8_n": len(light_samples), "heavy_W19_n": len(heavy_samples)},
        "grid": results,
        "fixed_decomposition": alt,
        "worst_case": {str(W): round(schedule_gap(worst, W) + fixed_med, 1) for W in (19, 38)},
        "verdict": {
            "question": "200 台 / 5000 端口下 P=90 是否满足 S ≤ P",
            "answer": "现有数据无法判定",
            "optimistic_W19": b_at[19]["B_wall"], "optimistic_W38": b_at[38]["B_wall"],
            "conservative_range": [a90["A_wall_lo"], a90["A_wall_hi"]],
            "blocking_assumption": "并发争抢是否随台数线性增长（C ∝ N）——只有一个规模样本，不可验证",
            "next_measurement": "放量到 120–150 台时在同一窗口跑 20 轮，直接测 C 的标度",
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已写 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
