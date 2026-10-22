"""W5-2：按 V7 §2.5 的口径现算 `Load` 与建议副本数。

**口径必须逐条对齐 §2.5.2 / §2.5.3，���许自己发明**：

| 规则 | 出处 | 本脚本怎么做 |
|---|---|---|
| `T_round,i` = 该设备在一个周期里占用工人的秒数 | §2.1 | `mac + side`（**不是** `duration_sec / 台数`——那是均摊值，§15.1 批过同��类统计量混用） |
| 逐台 P95 | §2.1 / §2.5.3 | 每台在窗口内各轮的 `T_round,i` 的 **P95**（nearest-rank）。**n<20 时按「样本不足」标注，不当定案值** |
| `Load(P) = Σ(逐台 P95) / P` | §2.1 | 逐台 P95 求和再除以 P。**不是**逐轮 `duration_sec` 的和 |
| 建议 `W` = `max(1, ceil(Load / 0.7))` | §2.5.2 第 1 条 | 照抄 |
| 建议取**最近 K=3 个独立测量批次的 Load 中位数**，且要给 min/中位/max 三值 | §2.5.2 第 2、3 条 | 窗口内按轮次切 3 批，每批算一个 Load，取中位数 |
| 慢台 = 该台 P95 > 2 × 该批全网 P95 中位数 | §2.5.2 第 4 条 | 照抄（**自相对**，不用绝对阈值） |
| 下调门槛：往下调必须**最近连续 3 批**的 Load 中位数都低于当前值对应的那一档 | §2.5.2 第 5 条 | 照抄。**任一批偏高则维持不动** |
| `n=3`（或样本不足 20）时 P95 不是 P95 | §2.5.3 | **明确标注**样本量，不当定案值 |

**统计量混用的两个坑（本脚本专门防）**：
① **P95 的 nearest-rank 与中位数不是一回事**——逐台 P95 的中位数 ≠ 全网 P95；
② **`Σ(逐台 P95)` 与 `Σ(逐轮墙钟)` 也不是一回事**——前者是容量口径，后者是吞吐口径。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, r"D:\test\NetPulse\backend")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_password  # noqa: E402

# 降频后的轮次从这条线开始（run 478 是 W2-1 之后的第一轮）。
# 477 是**首轮**（一档都没试过 -> 全采，176 秒），与后续轮不同口径，**不计入**。
BATCHES = 3
PERIODS = (60, 90, 180)
OCCUPANCY = 0.7


def nearest_rank_p95(values):
    """P95 的 nearest-rank：n 个样本取第 ceil(0.95n) 个（**最小值下标 1 起**）。

    **与中位数不是一回事**，也与「n=3 时取最大值」不是一回事——
    那个是样本太少时 nearest-rank 退化成的结果，**不是 P95 本身**。
    """
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    import math
    rank = max(1, math.ceil(0.95 * n))
    return ordered[rank - 1]


def median(values):
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def main():
    engine = make_engine(load_password())
    with Session(engine) as session:
        rows = session.execute(text(
            "select id, status, started_at, message from task_runs"
            " order by id desc limit 40")).all()
    rounds = []
    for rid, status, started_at, msg in rows:
        try:
            m = json.loads(msg)
        except ValueError:
            continue
        # **只取 `lock_mode='memory'` 的轮次**：它们是同一口径（同一锁模式、
        # 同一时间段、零失败），不受 Redis 时钟跳变干扰。
        # 早期轮次没有这个字段（redis 模式），**不混进同一批算**——
        # 「不同口径的数不能互串」是 §15.1 批过的同一类问题。
        if m.get("lock_mode") != "memory":
            continue
        per = m.get("per_switch_sec") or {}
        if not per:
            continue
        # **T_round,i = mac + side**（§2.1：一个周期占用工人的秒数）
        t_round = {}
        for sid, v in per.items():
            mac = v.get("mac")
            side = v.get("side")
            if mac is None:
                continue
            t_round[int(sid)] = float(mac) + float(side or 0.0)
        if not t_round:
            continue
        rounds.append({
            "id": rid, "status": status, "started_at": str(started_at),
            "duration": m.get("duration_sec"),
            "t_round": t_round,
            "failed": len(m.get("failed") or []),
            "side_skipped": m.get("side_skipped"),
        })
    rounds.sort(key=lambda r: r["id"])
    # **剔除首轮**（全档位试采，口径不同）
    rounds = [r for r in rounds if r["duration"] is not None and r["duration"] < 120]
    print(f"窗口内可用轮次: {len(rounds)}  （id {rounds[0]['id']} .. {rounds[-1]['id']}）")
    if len(rounds) < 2:
        print("样本不足，无法现算")
        return

    walls = [float(r["duration"]) for r in rounds]
    print(f"整轮墙钟: 中位 {median(walls):.1f}s  min {min(walls):.1f}  max {max(walls):.1f}")

    devices = sorted({sid for r in rounds for sid in r["t_round"]})
    print(f"设备数: {len(devices)}")

    # ---- 逐台 P95（全窗口）----
    per_device_p95 = {}
    for sid in devices:
        series = [r["t_round"][sid] for r in rounds if sid in r["t_round"]]
        per_device_p95[sid] = nearest_rank_p95(series)
    p95_values = list(per_device_p95.values())
    net_p95_median = median(p95_values)
    slow = [sid for sid, v in per_device_p95.items() if v > 2 * net_p95_median]
    print(f"\n=== 逐台 P95（全窗口 {len(rounds)} 轮，n={len(rounds)}）===")
    print(f"  Σ(逐台 P95) = {sum(p95_values):.1f}s")
    print(f"  逐台 P95 中位 = {net_p95_median:.2f}s   max = {max(p95_values):.2f}s")
    print(f"  慢台（P95 > 2 × 中位）= {len(slow)} 台 {slow[:10]}")
    if len(rounds) < 20:
        print("  ⚠ n<20：**P95 的样本量不足**（§2.5.3：n=3 时 P95 取到的是样本最大值，"
              "与 n=20 的第 95 百分位不是同一个统计量）——下面的值只能当参考，不能当定案值")

    print(f"\n=== 逐轮全网中位与慢台数（§2.5.3 第 1 条：窗口内逐轮都要展示）===")
    for r in rounds:
        vals = sorted(r["t_round"].values())
        med = median(vals)
        slow_n = sum(1 for v in vals if v > 2 * med)
        print(f"  run {r['id']}: 墙钟 {r['duration']:6.1f}s  逐台中位 {med:5.2f}s  "
              f"慢台 {slow_n:2d} 台  failed {r['failed']}")

    # ---- 3 批 ----
    # **批内样本数必须够**，否则 nearest-rank 的 P95 会退化成「批内最大值」
    # （n=2 时 P95 就是最大值，n=3 时也是）。这与 §2.5.3 批过的
    # 「n=3 不是 P95」是同一件事，**所以每批的 n 都要标出来**。
    size = max(1, len(rounds) // BATCHES)
    batches = []
    for i in range(BATCHES):
        part = rounds[i * size:(i + 1) * size] if i < BATCHES - 1 else rounds[i * size:]
        if not part:
            continue
        batch_p95 = {}
        for sid in devices:
            series = [r["t_round"][sid] for r in part if sid in r["t_round"]]
            if series:
                batch_p95[sid] = nearest_rank_p95(series)
        if not batch_p95:
            continue
        batches.append({
            "ids": [r["id"] for r in part],
            "n": len(part),
            "p95": batch_p95,
            "sum_p95": sum(batch_p95.values()),
            "wall": [float(r["duration"]) for r in part],
        })

    print(f"\n=== 3 批的 Load（§2.5.2 第 2 条：取中位数，三值都要给）===")
    for period in PERIODS:
        loads = [b["sum_p95"] / period for b in batches]
        walls_b = [median(b["wall"]) for b in batches]
        print(f"  P={period:>3}s: 各批 Load = " + " / ".join(f"{v:.3f}" for v in loads)
              + f"  -> min {min(loads):.3f} / 中位 {median(loads):.3f} / max {max(loads):.3f}")
        print(f"          该批墙钟中位 = " + " / ".join(f"{v:.1f}s" for v in walls_b)
              + f"   建议 W = {max(1, int(-(-median(loads) // OCCUPANCY)))}"
              f"（min 档 {max(1, int(-(-min(loads) // OCCUPANCY)))} / max 档 {max(1, int(-(-max(loads) // OCCUPANCY)))}）")
        for i, b in enumerate(batches):
            if b["n"] < 20:
                print(f"          ⚠ 批 {i+1} 只有 {b['n']} 轮：逐台 P95 **样本不足**，"
                      f"该批 Load 只能当参考（§2.5.3：n=3 时 P95 取到的是样本最大值）")

    print(f"\n=== 各批的慢台数 ===")
    for i, b in enumerate(batches):
        vals = list(b["p95"].values())
        med = median(vals)
        n_slow = sum(1 for v in vals if v > 2 * med)
        print(f"  批 {i+1}（id {b['ids'][0]}..{b['ids'][-1]}）: "
              f"ΣP95={b['sum_p95']:.1f}s  逐台中位={med:.2f}s  慢台 {n_slow} 台")

    print(f"\n=== 下调门槛检查（§2.5.2 第 5 条）===")
    current = 19
    for period in PERIODS:
        loads = [b["sum_p95"] / period for b in batches]
        mid = median(loads)
        threshold = current * OCCUPANCY
        below = all(v < threshold for v in loads)
        rec = max(1, int(-(-mid // OCCUPANCY)))
        print(f"  P={period:>3}s: 连续 3 批 Load 都低于 {current}×{OCCUPANCY}={threshold:.3f}？ "
              f"{'是' if below else '否'}  -> 建议 W={rec}（当前 {current}）"
              f"{'  -> **可以下调**' if rec < current and below else ''}")
    print("\n（提示：`W` 是「一台设备一轮要在 P 内跑完」的配额，不是「越大越快」的旋钮——"
          "§2.5 的 2026-10-20 备注记着 W 8->19 只快 1.21× 而逐台耗时反涨 85%。）")


if __name__ == "__main__":
    main()
