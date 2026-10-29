"""D18 的量化：per-host 锁的覆盖时长，补锁前 vs 补锁后。

**只读**：读 `task_runs.message.per_switch_sec`，不连设备、不写库。

口径：
- `mac` 段 = `fetch_switch` 里持锁的那一段（补锁前**只有**这一段）。
- `side` 段 = `collect_side_blobs`（补锁前不持锁，D18 后持锁）。
- 逐台取**中位数**（不报 p95：样本数 = 轮数，n 小时 nearest-rank 的 p99 就是 max，
  与 §15.2 第 3 项同一个坑）。
- 覆盖占比 = `Σmac / Σ(mac+side)`，按台算中位后再取中位，避免被单台巨慢的 side 拖偏。

跑法（在 backend 下）：
    .venv/bin/python ../test/2026-10-28-p0-plan/lock_coverage.py
"""

import io
import json
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401  注册 dm 方言
from sqlalchemy import select
from sqlalchemy.orm import Session

from netpulse.db import make_engine
from netpulse.models import TaskRun

ROUNDS = 40          # 最多看最近 40 轮
MIN_SWITCHES = 20    # 只统计整轮（≥20 台有逐台耗时），单台探针轮不计


def password() -> str:
    import os
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


engine = make_engine(password())
with Session(engine) as session:
    rows = session.scalars(
        select(TaskRun).where(TaskRun.task_name == "collect_snmp")
        .order_by(TaskRun.id.desc()).limit(ROUNDS)
    ).all()

per_switch = {}
rounds_used = []
for row in rows:
    try:
        message = json.loads(row.message or "{}")
    except ValueError:
        continue
    timings = message.get("per_switch_sec") or {}
    if len(timings) < MIN_SWITCHES:
        continue
    if message.get("lock_mode") != "redis":
        continue
    rounds_used.append({"id": row.id, "started_at": str(row.started_at),
                        "switches": len(timings),
                        "duration_sec": message.get("duration_sec")})
    for key, value in timings.items():
        if not isinstance(value, dict):
            continue
        mac = value.get("mac")
        side = value.get("side")
        item = per_switch.setdefault(int(key), {"mac": [], "side": []})
        if isinstance(mac, (int, float)):
            item["mac"].append(float(mac))
        if isinstance(side, (int, float)):
            item["side"].append(float(side))

mac_by_switch = {sid: statistics.median(v["mac"]) for sid, v in per_switch.items() if v["mac"]}
side_by_switch = {sid: statistics.median(v["side"]) for sid, v in per_switch.items() if v["side"]}
both = sorted(set(mac_by_switch) & set(side_by_switch))
share = [mac_by_switch[sid] / (mac_by_switch[sid] + side_by_switch[sid])
         for sid in both if (mac_by_switch[sid] + side_by_switch[sid]) > 0]

print(f"轮次样本：{len(rounds_used)} 轮（lock_mode=redis、≥{MIN_SWITCHES} 台有逐台耗时）")
for item in rounds_used[:10]:
    print(f"  id={item['id']} {item['started_at']} 台数={item['switches']} "
          f"整轮={item['duration_sec']}s")
if len(rounds_used) > 10:
    print(f"  …（其余 {len(rounds_used) - 10} 轮略）")

print(f"\n逐台中位：mac 段 {len(mac_by_switch)} 台 / side 段 {len(side_by_switch)} 台")
print(f"  mac 中位 = {statistics.median(mac_by_switch.values()):.2f}s "
      f"（max {max(mac_by_switch.values()):.2f}s）")
print(f"  side 中位 = {statistics.median(side_by_switch.values()):.2f}s "
      f"（max {max(side_by_switch.values()):.2f}s）")
print(f"\n覆盖占比（mac / (mac+side)）中位 = {statistics.median(share):.1%}"
      f"  → 补锁后覆盖 = {1 - statistics.median(share):.1%} 的增量")
print(f"  Σ mac = {sum(mac_by_switch.values()):.1f}s，"
      f"Σ side = {sum(side_by_switch.values()):.1f}s，"
      f"Σ(mac+side) = {sum(mac_by_switch[s] + side_by_switch[s] for s in both):.1f}s")

out = {
    "rounds_used": rounds_used,
    "switches_mac": len(mac_by_switch),
    "switches_side": len(side_by_switch),
    "mac_median_sec": round(statistics.median(mac_by_switch.values()), 3),
    "mac_max_sec": round(max(mac_by_switch.values()), 3),
    "side_median_sec": round(statistics.median(side_by_switch.values()), 3),
    "side_max_sec": round(max(side_by_switch.values()), 3),
    "coverage_share_median_before": round(statistics.median(share), 4),
    "sum_mac_sec": round(sum(mac_by_switch.values()), 1),
    "sum_side_sec": round(sum(side_by_switch.values()), 1),
}
path = Path(__file__).with_suffix(".json")
path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"\n已写 {path.name}")