"""向导初值。15 秒只是占位，不是 T_snmp，也不是建议 W。

容量建议另算：最近 3 个独立批次的 `Load` 中位数。不足 3 批只列出已有批次，不出数。
`W_rec = max(1, ceil(Load / 0.7))`。

**2026-10-17 三批齐了，中位数 12.810 已定案**（min 10.034 / max 19.020，极差 1.90×），
对应 `W_rec(60)=19`、`W_rec(90)=13`、`W_rec(180)=7`。
**必须同时给 min / 中位 / max** —— `Load` 的不确定度（1.90×）远大于它与档位的关系，
只给单值会把 7~13 个副本的不确定性藏起来。
**建议值只是预览，`capacity_advice()` 不写 `COLLECT_REPLICAS`**，未经人工确认不改运行值。

⚠ 前两批是从 `test/` 下的产物现算的，而 `test/` 是**可随时清理**的工作区 ——
**产品行为不该依赖临时目录**，所以第三批在这里另有固化常量，文件不在时用它。
"""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path

T_ONBOARD_SEC = 15
ROOT = Path(__file__).resolve().parents[2]
PERF_FIXTURE = ROOT / "backend" / "tests" / "fixtures" / "perf_per_device.json"
LCB20_FIXTURE = ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95_lcb20.json"


def w_init(n: int, period_sec: int) -> int:
    if n < 0 or period_sec <= 0:
        raise ValueError("bad wizard input")
    return max(1, math.ceil(n * T_ONBOARD_SEC / period_sec / 0.7))


def w_rec(load: float) -> int:
    if load < 0:
        raise ValueError("bad load")
    return max(1, math.ceil(load / 0.7))


def nearest_rank_p95(samples: list[float]) -> float:
    """`ceil(0.95 * n)`，1 起计。A4′ 与 10-16 那批用这个定义才对得上 77 台。"""
    ordered = sorted(samples)
    if not ordered:
        raise ValueError("empty samples")
    rank = math.ceil(0.95 * len(ordered))
    return float(ordered[rank - 1])


def slow_devices(p95_by_id: dict[int, float]) -> list[int]:
    """慢台 = 该台 P95 > 2 × 本批全网 P95 中位数。阈值跟着这一批走。"""
    if not p95_by_id:
        return []
    midpoint = statistics.median(p95_by_id.values())
    return sorted(switch_id for switch_id, p95 in p95_by_id.items() if p95 > 2 * midpoint)


def describe_batch(label: str, p95_by_id: dict[int, float], *, note: str) -> dict:
    total = sum(p95_by_id.values())
    load = total / 60.0
    slow = slow_devices(p95_by_id)
    slow_sum = sum(p95_by_id[switch_id] for switch_id in slow)
    return {
        "label": label,
        "devices": len(p95_by_id),
        "load_p60": round(load, 3),
        "w_rec": w_rec(load),
        "slow_count": len(slow),
        "slow_share": round(slow_sum / total, 3) if total else 0.0,
        "note": note,
    }


def describe_load_only(label: str, *, load_p60: float, slow_count: int, devices: int,
                       slow_share: float, note: str) -> dict:
    """只给已定案的统计量，不给逐台 P95。

    **为什么需要这一条**：`load_observed_batches()` 的两个批次是从 `test/` 下的产物**现算**的，
    而 AGENTS.md 写明 `test/` 是**可随时清理**的临时工作区。
    清理之后向导会退化成「样本不足、不出建议副本数」——**产品行为依赖临时目录，不是能接受的设计**。
    所以第三批（已定案）在这里**固化成常量**：原始产物还在时可现算核对，不在时用固化值。
    """
    return {
        "label": label,
        "devices": devices,
        "load_p60": round(load_p60, 3),
        "w_rec": w_rec(load_p60),
        "slow_count": slow_count,
        "slow_share": slow_share,
        "note": note,
    }


# 第三批已定案（V7 §2.5，2026-10-17）。**固化的目的是不让产品行为依赖 `test/` 目录。**
# ΣT_p95 = 768.60s / 77 台；慢台 19 台（P95 > 2 × 本批中位 4.642s = 9.284s）。
E1_20261017 = dict(load_p60=12.810, slow_count=19, devices=77, slow_share=0.787)
E1_FIXTURE = ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95e1_20261017.json"
E1_LABEL = "8 列含 ifLastChange（2026-10-17 第三批）"
E1_NOTE = ("慢台 19 台（27 / 16 / 19 三批里居中），单台 max 74.58s 是三批最高；"
           "慢台占 ΣT_p95 的 68%（A4′ 83% / 10-16 58%）。"
           "逐台 P95 中位只从 4.26s 动到 4.64s —— 变的是尾部，不是中位数。")


def load_observed_batches() -> list[dict]:
    """三批已经落盘的测量。文件不在时当没有这一批，不编一个 Load。"""
    batches = []
    if PERF_FIXTURE.is_file():
        payload = json.loads(PERF_FIXTURE.read_text(encoding="utf-8"))
        prime = payload.get("a4_prime") or {}
        p95 = {int(item["id"]): float(item["p95"]) for item in prime.get("devices") or [] if item.get("p95") is not None}
        if p95:
            batches.append(describe_batch(
                "A4′ 7 列（2026-10-15）",
                p95,
                note="W_rec 按上界读，不是定值。这一批的慢台把 Load 抬高了。",
            ))
    if LCB20_FIXTURE.is_file():
        payload = json.loads(LCB20_FIXTURE.read_text(encoding="utf-8"))
        p95 = {}
        for item in payload.get("switches") or []:
            samples = [float(value) for value in item.get("samples") or []]
            if samples:
                p95[int(item["id"])] = nearest_rank_p95(samples)
        if p95:
            batches.append(describe_batch(
                "8 列含 ifLastChange（2026-10-16）",
                p95,
                note="与 A4′ 同参数不同一天。差在当天有多少台丢包，不在这一列本身。",
            ))
    # ---- 第三批：文件在就现算（可与固化值核对），不在就用固化值 ----
    if E1_FIXTURE.is_file():
        payload = json.loads(E1_FIXTURE.read_text(encoding="utf-8"))
        p95 = {}
        for item in payload.get("switches") or []:
            samples = [float(value) for value in item.get("samples") or []]
            if samples:
                p95[int(item["id"])] = nearest_rank_p95(samples)
        if p95:
            batches.append(describe_batch(E1_LABEL, p95, note=E1_NOTE))
            # 现算值与固化值不一致就是数据或口径变了，**不静默采用任何一个**
            live = batches[-1]["load_p60"]
            if abs(live - E1_20261017["load_p60"]) > 0.005:
                batches[-1]["note"] += (
                    f" ⚠ 现算 Load={live} 与固化值 {E1_20261017['load_p60']} 不一致，"
                    f"产物或口径可能变了，需复核后再定案。")
    else:
        batches.append(describe_load_only(E1_LABEL, note=E1_NOTE, **E1_20261017))
    return batches


def capacity_advice(batches: list[dict] | None = None) -> dict:
    """不足 3 批不出建议副本数。预览调用它，不写 `COLLECT_REPLICAS`。"""
    rows = load_observed_batches() if batches is None else list(batches)
    loads = [row["load_p60"] for row in rows]
    suggested = None
    spread = None
    if len(rows) >= 3:
        ordered = sorted(loads)
        mid = ordered[len(ordered) // 2]
        suggested = w_rec(mid)
        # 只给单值会把不确定性藏起来，所以 min/max 一起给（V7 §2.5，2026-10-17 定案）
        spread = {
            "load_min": ordered[0], "load_median": mid, "load_max": ordered[-1],
            "w_rec_min": w_rec(ordered[0]), "w_rec_median": suggested,
            "w_rec_max": w_rec(ordered[-1]),
            "ratio": round(ordered[-1] / ordered[0], 2) if ordered[0] else None,
        }
    return {
        "batches_observed": len(rows),
        "batches_required": 3,
        "sufficient": len(rows) >= 3,
        "message": "样本不足，不出建议副本数" if len(rows) < 3 else "建议副本数取最近 3 批 Load 的中位数",
        "suggested_w": suggested,
        "spread": spread,
        "batches": rows,
        "writes_collect_replicas": False,
    }
