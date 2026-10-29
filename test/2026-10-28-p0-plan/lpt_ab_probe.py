"""D19 真机 A/B：派发顺序 LPT（慢的先派） vs 现状（`switch_id` 升序）。

**只读设备**：整轮走 SNMP 主路径 + 旁路列，`ENFORCE_MODE` 强制 `off`（不下发任何命令）。
每轮是一条完整的产品轮次（`run_collect_round`），会正常写 `task_runs` 与台账——
这是产品行为，不是探针自造；本脚本不额外写任何业务表。

设计：
- 两组各 `ROUNDS_PER_ARM` 轮，**随机分配（固定种子）**，不是 ABAB——
  旁路列档位按 `round_no` 轮转，ABAB 会让某一支系统性地多采某些档。
- 每轮前拿全局轮次锁（`process_round_lock`），与 beat / 手工轮互斥。
- 基线组把 `collect_worker.dispatch_order` 打成返回空列表（= 原来的 `switch_id` 升序），
  **不新增产品开关**；LPT 组走真实实现。
- 判定只看**墙钟中位数**；n=10 时 nearest-rank 的 p95 就是 max，不报 p95（§15.2 第 3 项同一个坑）。

跑法（在 backend 下，前台/后台都可以）：
    .venv/bin/python ../test/2026-10-28-p0-plan/lpt_ab_probe.py
"""

import io
import json
import os
import random
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

os.environ.setdefault("ENFORCE_MODE", "off")

import netpulse.dm_dialect  # noqa: F401  注册 dm 方言
from sqlalchemy.orm import Session

from netpulse import collect_worker
from netpulse.collect_store import collect_targets
from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.host_lock import process_round_lock

WARMUP_ROUNDS = int(os.environ.get("LPT_AB_WARMUP", "1"))
ROUNDS_PER_ARM = int(os.environ.get("LPT_AB_ROUNDS", "10"))
WORKERS = int(os.environ.get("LPT_AB_WORKERS", "19"))
SEED = int(os.environ.get("LPT_AB_SEED", "20261029"))
OUT = Path(__file__).with_name("lpt_ab_probe.json")


def password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def master_key() -> str:
    env = os.environ.get("APP_MASTER_KEY")
    if env:
        return env.strip()
    return (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()


def run_once(session, keys, arm: str) -> dict:
    order = [switch.id for switch in collect_targets(session)] if arm == "lpt" else []
    started = time.monotonic()
    if arm == "baseline":
        with patch.object(collect_worker, "dispatch_order",
                          lambda sess, switch_ids, **kwargs: []):
            result = collect_worker.run_collect_round(session, keys=keys, workers=WORKERS)
    else:
        result = collect_worker.run_collect_round(session, keys=keys, workers=WORKERS)
    wall = round(time.monotonic() - started, 3)
    session.commit()
    if not result.get("dispatched"):
        return {"arm": arm, "wall_sec": wall, "dispatched": False,
                "reason": result.get("reason")}
    outcome = result["outcome"]
    counts = outcome.counts()
    timings = result.get("timings") or {}
    macs = [item["mac"] for item in timings.values() if isinstance(item.get("mac"), (int, float))]
    sides = [item["side"] for item in timings.values() if isinstance(item.get("side"), (int, float))]
    return {
        "arm": arm,
        "wall_sec": wall,
        "dispatched": True,
        "round_id": result.get("round_id"),
        "task_run": (result.get("task_run") or {}).get("id"),
        "task_status": (result.get("task_run") or {}).get("status"),
        "counts": counts,
        "settled": outcome.settled is not None,
        "side_skipped": result.get("side_skipped"),
        "lock_mode": result.get("lock_mode"),
        "lock_degraded": result.get("lock_degraded"),
        "sum_mac_sec": round(sum(macs), 1),
        "sum_side_sec": round(sum(sides), 1),
        "max_mac_sec": round(max(macs), 2) if macs else None,
        "dispatch_head": order[:8],
    }


def summarize(rows: list[dict]) -> dict:
    walls = [row["wall_sec"] for row in rows]
    return {
        "n": len(walls),
        "wall_median_sec": round(statistics.median(walls), 3) if walls else None,
        "wall_min_sec": round(min(walls), 3) if walls else None,
        "wall_max_sec": round(max(walls), 3) if walls else None,
        "success_median": statistics.median(
            [row.get("counts", {}).get("success", 0) for row in rows]) if rows else None,
    }


def main() -> int:
    engine = make_engine(password())
    keys = load_keys(master_key())
    from netpulse import enforce_service

    mode = enforce_service.mode()
    if mode != "off":
        print(f"REFUSED: ENFORCE_MODE={mode}，A/B 只允许 off")
        return 2

    record = {
        "probe": "D19 LPT 派发顺序真机 A/B",
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "workers": WORKERS,
        "rounds_per_arm": ROUNDS_PER_ARM,
        "seed": SEED,
        "enforce_mode": mode,
        "rounds": [],
    }
    plan = ["lpt"] * ROUNDS_PER_ARM + ["baseline"] * ROUNDS_PER_ARM
    random.Random(SEED).shuffle(plan)

    with Session(engine) as session:
        targets = collect_targets(session)
        print(f"目标 {len(targets)} 台，W={WORKERS}，每支 {ROUNDS_PER_ARM} 轮（随机序，种子 {SEED}）")

        lock = process_round_lock()
        for index in range(WARMUP_ROUNDS):
            if not lock.try_acquire(600):
                print("REFUSED: 全局轮次锁被占用（beat 或手工轮正在跑）")
                return 3
            try:
                row = run_once(session, keys, "lpt")
            finally:
                lock.release()
            print(f"预热 {index + 1}: {row}")
            record["warmup"] = row

        consecutive_bad = 0
        for index, arm in enumerate(plan, start=1):
            if not lock.try_acquire(600):
                print(f"第 {index} 轮：全局轮次锁被占用，停止")
                break
            try:
                row = run_once(session, keys, arm)
            finally:
                lock.release()
            record["rounds"].append(row)
            success = row.get("counts", {}).get("success", 0)
            print(f"[{index:02d}/{len(plan)}] {arm:<8} wall={row['wall_sec']:>7.2f}s "
                  f"success={success:>2} side_skipped={row.get('side_skipped')} "
                  f"task={row.get('task_run')} status={row.get('task_status')}")
            consecutive_bad = consecutive_bad + 1 if success < 50 else 0
            if consecutive_bad >= 3:
                print("连续三轮成功台数 < 50，环境异常，停止")
                break
            record["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            OUT.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")

    clean = [row for row in record["rounds"]
             if row.get("dispatched") and row.get("counts", {}).get("success", 0) >= 60]
    record["summary"] = {
        arm: summarize([row for row in clean if row["arm"] == arm])
        for arm in ("baseline", "lpt")
    }
    base = record["summary"]["baseline"]["wall_median_sec"]
    lpt = record["summary"]["lpt"]["wall_median_sec"]
    if base is not None and lpt is not None:
        record["delta_median_sec"] = round(base - lpt, 3)
        record["delta_pct"] = round((base - lpt) / base * 100, 1) if base else None
    delta = record.get("delta_median_sec")
    if delta is None:
        record["verdict"] = "INCONCLUSIVE"
    elif delta > 0:
        record["verdict"] = "PASS（LPT 更快）"
    else:
        record["verdict"] = "FAIL（没有更快）"
    record["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    OUT.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("\n=== 汇总（只算成功台数 ≥60 的整轮）===")
    for arm in ("baseline", "lpt"):
        print(f"  {arm:<8} {record['summary'][arm]}")
    print(f"  Δ中位 = {record.get('delta_median_sec')}s ({record.get('delta_pct')}%)")
    print(f"  结论：{record['verdict']}")
    print(f"  已写 {OUT.name}")
    return 0 if record["verdict"].startswith("PASS") else 1


if __name__ == "__main__":
    sys.exit(main())